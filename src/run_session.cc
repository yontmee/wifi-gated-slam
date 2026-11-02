#include <stella_vslam/system.h>
#include <stella_vslam/config.h>
#include <stella_vslam/camera/base.h>
#include <stella_vslam/data/keyframe.h>
#include <stella_vslam/publish/frame_publisher.h>
#include <stella_vslam/publish/map_publisher.h>
#include <stella_vslam/baseline_trace.h>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
using namespace stella_vslam;

static std::vector<std::string> csv(const std::string& line) {
    std::vector<std::string> fields;
    std::string field;
    bool quoted = false, closed = false;
    for (size_t i = 0; i < line.size(); ++i) {
        char c = line[i];
        if (quoted) {
            if (c == '"') {
                if (i + 1 < line.size() && line[i + 1] == '"') { field += '"'; ++i; }
                else { quoted = false; closed = true; }
            } else field += c;
        } else if (c == ',') { fields.push_back(field); field.clear(); closed = false; }
        else if (c == '"' && field.empty() && !closed) quoted = true;
        else { if (closed || c == '"') throw std::runtime_error("Malformed CSV quotes"); field += c; }
    }
    if (quoted) throw std::runtime_error("Unclosed CSV quote/multiline filename unsupported");
    fields.push_back(field);
    return fields;
}
static std::string quote(const std::string& s) {
    std::string r = "\"";
    for (char c : s) { if (c == '"') r += '"'; r += c; }
    return r + '"';
}
static bool inside(const fs::path& child, const fs::path& parent) {
    auto a = child.begin(), b = parent.begin();
    for (; b != parent.end(); ++a, ++b) if (a == child.end() || *a != *b) return false;
    return true;
}
static std::ofstream output(const fs::path& p, const std::string& header = "") {
    if (fs::exists(p)) throw std::runtime_error("Refusing overwrite: " + p.string());
    std::ofstream out;
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.open(p); out << header; return out;
}
struct Frame { int64_t ns; std::string relative; size_t line; std::string depth_relative; double seconds() const { return double(ns) / 1e9; } };

static std::vector<Frame> frames(const fs::path& session, const fs::path& image_root) {
    std::ifstream in(session / "camera/frames.csv");
    if (!in) throw std::runtime_error("Cannot read camera/frames.csv");
    std::string line;
    if (!std::getline(in, line)) throw std::runtime_error("Empty frames.csv");
    if (line.compare(0, 3, "\xef\xbb\xbf") == 0) line.erase(0, 3);
    if (!line.empty() && line.back() == '\r') line.pop_back();
    auto header = csv(line);
    auto col = [&](const std::string& name) {
        auto it = std::find(header.begin(), header.end(), name);
        if (it == header.end()) throw std::runtime_error("Missing frames.csv column: " + name);
        return size_t(it - header.begin());
    };
    const size_t tc = col("host_utc_ns"), pc = col("frame_filename");
    const auto dit = std::find(header.begin(), header.end(), "depth_filename");
    const size_t dc = size_t(dit - header.begin());
    std::vector<Frame> result;
    std::set<int64_t> timestamps;
    std::set<std::string> names;
    size_t n = 1;
    while (std::getline(in, line)) {
        ++n; if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto row = csv(line);
        if (row.size() != header.size()) throw std::runtime_error("CSV column count mismatch at line " + std::to_string(n));
        std::string name = row[pc]; std::replace(name.begin(), name.end(), '\\', '/');
        if (name.empty() || name.find(':') != std::string::npos || fs::path(name).is_absolute())
            throw std::runtime_error("Invalid frame filename at line " + std::to_string(n));
        for (const auto& part : fs::path(name)) if (part == "..") throw std::runtime_error("Path traversal in frames.csv");
        const auto raw = fs::canonical(session / "camera" / name);
        const auto image = fs::canonical(image_root / name);
        if (!inside(raw, fs::canonical(session / "camera")) || !inside(image, image_root) || !fs::is_regular_file(image))
            throw std::runtime_error("Missing/outside input image: " + name);
        const auto& text = row[tc];
        if (text.empty() || text.find_first_not_of("0123456789") != std::string::npos)
            throw std::runtime_error("Noninteger host_utc_ns at line " + std::to_string(n));
        const int64_t ns = std::stoll(text);
        if (ns <= 0 || !timestamps.insert(ns).second || !names.insert(raw.string()).second)
            throw std::runtime_error("Duplicate/invalid timestamp or frame at line " + std::to_string(n));
        result.push_back({ns, name, n, dc < row.size() ? row[dc] : ""});
    }
    if (!in.eof()) throw std::runtime_error("Error reading frames.csv");
    if (result.empty()) throw std::runtime_error("No frames in frames.csv");
    std::sort(result.begin(), result.end(), [](const Frame& a, const Frame& b) { return a.ns < b.ns; });
    for (size_t i = 1; i < result.size(); ++i)
        if (result[i].seconds() <= result[i - 1].seconds()) throw std::runtime_error("Timestamp collision in double seconds");
    return result;
}
static void pose(std::ostream& out, const Mat44_t& wc, char sep) {
    const Quat_t q(wc.block<3, 3>(0, 0));
    out << std::setprecision(17) << wc(0,3) << sep << wc(1,3) << sep << wc(2,3) << sep
        << q.x() << sep << q.y() << sep << q.z() << sep << q.w();
}
int main(int argc, char** argv) {
    try {
        std::map<std::string, std::string> args;
        for (int i = 1; i < argc; i += 2) {
            if (i + 1 >= argc || !args.emplace(argv[i], argv[i+1]).second) throw std::runtime_error("Expected unique --option value pairs");
        }
        const std::set<std::string> allowed = {"--session","--config","--vocab","--output","--load-map","--image-root","--mask","--drain-timeout","--replay-rate"};
        for (const auto& a : args) if (!allowed.count(a.first)) throw std::runtime_error("Unknown option: " + a.first);
        for (const auto& key : {"--session","--config","--vocab","--output"})
            if (!args.count(key)) throw std::runtime_error(std::string("Required: ") + key);
        const fs::path session = fs::canonical(args.at("--session"));
        const fs::path out = fs::weakly_canonical(args.at("--output"));
        if (inside(out, session)) throw std::runtime_error("Output must be outside read-only session");
        fs::create_directories(out);
        const fs::path image_root = fs::canonical(args.count("--image-root") ? fs::path(args.at("--image-root")) : session / "camera");
        const auto input = frames(session, image_root);
        const double replay_rate = args.count("--replay-rate") ? std::stod(args.at("--replay-rate")) : 0.;
        if (!std::isfinite(replay_rate) || replay_rate < 0) throw std::runtime_error("Invalid replay rate");
        const auto cfg = std::make_shared<config>(args.at("--config"));
        for (const auto& name : {"map.msg", "frame_trajectory.tum", "keyframe_trajectory.tum", "keyframes_final.csv"})
            if (fs::exists(out / name)) throw std::runtime_error(std::string("Refusing overwrite: ") + name);
        {
            auto f = output(out / "loop_candidates.csv", "query_kf_id,query_timestamp_s,cand_kf_id,cand_timestamp_s,bow_score,bow_rank,passed_score_filter,passed_continuity,geo_verified,n_inliers,accepted_loop,stage_rejected\n");
            auto k = output(out / "keyframes_created.csv", "kf_id,timestamp_s,tx,ty,tz,qx,qy,qz,qw\n");
        }
        if (setenv("STELLA_BASELINE_LOG_DIR", out.c_str(), 1)) throw std::runtime_error("setenv failed");
        auto log = output(out / "frames.csv", "sequence,input_csv_line,frame_filename,host_utc_ns,timestamp_s,read_ms,feed_ms,tracking_state,pose_valid\n");
        auto online = output(out / "online_frame_trajectory.tum");
        stella_vslam::system slam(cfg, args.at("--vocab"));
        bool running = false;
        try {
            if (args.count("--load-map")) {
                if (!slam.load_map_database(args.at("--load-map"))) throw std::runtime_error("Map load failed");
                std::vector<std::shared_ptr<data::keyframe>> loaded;
                slam.get_map_publisher()->get_keyframes(loaded);
                for (const auto& k : loaded) baseline::record_keyframe(k);
            }
            slam.startup(!args.count("--load-map")); running = true;
            cv::Mat mask;
            if (args.count("--mask")) {
                mask = cv::imread(args.at("--mask"), cv::IMREAD_GRAYSCALE);
                if (mask.empty()) throw std::runtime_error("Cannot read rectification mask");
            }
            const auto* camera = slam.get_camera();
            const bool rgbd = camera->setup_type_ == camera::setup_type_t::RGBD;
            auto depthlog = output(out / "depth_frames.csv", "sequence,host_utc_ns,depth_filename,nonzero_pixels,total_pixels\n");
            if (!mask.empty() && (mask.cols != int(camera->cols_) || mask.rows != int(camera->rows_))) throw std::runtime_error("Mask dimensions mismatch");
            size_t seq = 0, valid_count = 0;
            const auto replay_start = Clock::now();
            for (const auto& frame : input) {
                if (replay_rate > 0) {
                    // Only pace wall-clock delivery. The original absolute UTC
                    // timestamp passed to SLAM below is unchanged.
                    const auto delay = std::chrono::duration<double>(double(frame.ns - input.front().ns) / 1e9 / replay_rate);
                    std::this_thread::sleep_until(replay_start + std::chrono::duration_cast<Clock::duration>(delay));
                }
                const auto t0 = Clock::now();
                // OpenCV decodes the PNG into BGR. Convert to the RGB declared in the YAML.
                cv::Mat image = cv::imread((image_root / frame.relative).string(), cv::IMREAD_UNCHANGED);
                if (image.empty() || image.type() != CV_8UC3 || image.cols != int(camera->cols_) || image.rows != int(camera->rows_))
                    throw std::runtime_error("Unreadable/wrong type/wrong dimensions PNG: " + frame.relative);
                cv::cvtColor(image, image, cv::COLOR_BGR2RGB);
                cv::Mat depth;
                if (rgbd) {
                    auto name = frame.depth_relative;
                    std::replace(name.begin(), name.end(), '\\', '/');
                    if (name.empty() || name.find(':') != std::string::npos || fs::path(name).is_absolute())
                        throw std::runtime_error("Invalid/missing depth filename");
                    for (const auto& part : fs::path(name)) if (part == "..") throw std::runtime_error("Unsafe depth path");
                    const auto raw_depth = fs::canonical(session / "camera" / name);
                    const auto derived_depth = fs::canonical(image_root / name);
                    if (!inside(raw_depth, fs::canonical(session / "camera")) || !inside(derived_depth, image_root))
                        throw std::runtime_error("Depth outside camera folder");
                    depth = cv::imread(derived_depth.string(), cv::IMREAD_UNCHANGED);
                    if (depth.empty() || depth.type() != CV_16UC1 || depth.size() != image.size())
                        throw std::runtime_error("Unreadable/wrong type/dimensions depth PNG: " + name);
                    depthlog << seq << ',' << frame.ns << ',' << quote(name) << ',' << cv::countNonZero(depth) << ',' << depth.total() << '\n';
                    depthlog.flush();
                }
                const auto t1 = Clock::now();
                const auto wc = rgbd ? slam.feed_RGBD_frame(image, depth, frame.seconds(), mask)
                                     : slam.feed_monocular_frame(image, frame.seconds(), mask);
                const auto t2 = Clock::now();
                const std::string state = slam.get_frame_publisher()->get_tracking_state();
                if (state.empty()) throw std::runtime_error("Unknown tracker state");
                const bool valid = wc && wc->allFinite() && state == "Tracking";
                log << seq++ << ',' << frame.line << ',' << quote(frame.relative) << ',' << frame.ns << ','
                    << std::setprecision(17) << frame.seconds() << ','
                    << std::chrono::duration<double, std::milli>(t1-t0).count() << ','
                    << std::chrono::duration<double, std::milli>(t2-t1).count() << ',' << state << ',' << valid << '\n';
                log.flush();
                if (valid) { online << std::setprecision(17) << frame.seconds() << ' '; pose(online, *wc, ' '); online << '\n'; ++valid_count; }
                if (slam.terminate_is_requested()) throw std::runtime_error("SLAM requested early termination");
                if (fs::exists(out / "RESET_OCCURRED")) throw std::runtime_error("Upstream tracker reset occurred; run aborted to avoid mixing reused keyframe IDs");
                if (slam.reset_is_requested()) throw std::runtime_error("SLAM requested reset; fail to preserve unambiguous keyframe IDs");
                if (seq % 100 == 0) std::cout << "Processed " << seq << '/' << input.size() << " state=" << state << std::endl;
            }
            log.close(); online.close();
            auto timing = output(out / "processing_timing.json");
            timing << std::setprecision(17) << "{\"replay_rate\":" << replay_rate
                   << ",\"feed_wall_seconds\":" << std::chrono::duration<double>(Clock::now()-replay_start).count()
                   << ",\"input_span_seconds\":" << double(input.back().ns-input.front().ns)/1e9
                   << ",\"input_frames\":" << input.size() << "}\n";
            timing.close();
            const double timeout = args.count("--drain-timeout") ? std::stod(args.at("--drain-timeout")) : 600.;
            if (!std::isfinite(timeout) || timeout <= 0) throw std::runtime_error("Invalid drain timeout");
            slam.baseline_wait_until_idle(timeout);
            slam.shutdown(); running = false;
            if (!valid_count) throw std::runtime_error("No tracked poses: monocular initialization/relocalization failed");
            slam.save_frame_trajectory((out / "frame_trajectory.tum").string(), "TUM");
            slam.save_keyframe_trajectory((out / "keyframe_trajectory.tum").string(), "TUM");
            if (!slam.save_map_database((out / "map.msg").string())) throw std::runtime_error("Map save failed");
            std::vector<std::shared_ptr<data::keyframe>> keyframes;
            slam.get_map_publisher()->get_keyframes(keyframes);
            std::sort(keyframes.begin(), keyframes.end(), [](const auto& a, const auto& b) { return a->id_ < b->id_; });
            auto kfout = output(out / "keyframes_final.csv", "kf_id,timestamp_s,tx,ty,tz,qx,qy,qz,qw\n");
            for (const auto& k : keyframes) { kfout << k->id_ << ',' << std::setprecision(17) << k->timestamp_ << ','; pose(kfout, k->get_pose_wc(), ','); kfout << '\n'; }
            kfout.close();
            for (const auto& name : {"frame_trajectory.tum", "keyframe_trajectory.tum", "map.msg"})
                if (!fs::exists(out / name) || !fs::file_size(out / name)) throw std::runtime_error(std::string("Missing/empty output: ") + name);
            std::cout << "RUN OK: " << input.size() << " frames, " << keyframes.size() << " retained keyframes" << std::endl;
        } catch (...) {
            if (running) slam.shutdown();
            throw;
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "ERROR: " << e.what() << std::endl;
        return 1;
    }
}
