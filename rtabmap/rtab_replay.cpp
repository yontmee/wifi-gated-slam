// Offline replay of recorded RGB-D sessions through RTAB-Map, one or more sessions into one database.
// Which frames enter SLAM depends only on timestamps (--rate, --phase), never on wall clock. Single-threaded.
//
//   rtab_replay --sessions <dir>[,<dir>...] --out <run_dir> --mode off|g1|g2|casc [--wifi-extra <dir>,...]
//               [--init-db <base.db>] [--phase k/n] [--odom compute|cache] [--bin-data 0|1] [--keep-db 0|1] [--all-graph 1]
//   rtab_replay --test-gate <vectors.txt> --sessions <dir>     (C++ gate against recorded stella decisions)
//
// <dir> is prepare_session.py output. --mode off: the gate only logs. Built without RTABMAP_WIFI_GATE (stock library)
// --mode must be off and nothing is logged per query. --wifi-extra: sessions already in --init-db (for the gate's lookups).
// --all-graph: also all_links.csv and all_poses.csv over every connected component (multi-session runs).
#include <rtabmap/core/CameraModel.h>
#include <rtabmap/core/Memory.h>
#include <rtabmap/core/Odometry.h>
#include <rtabmap/core/OdometryInfo.h>
#include <rtabmap/core/Parameters.h>
#include <rtabmap/core/Rtabmap.h>
#include <rtabmap/core/SensorData.h>
#include <rtabmap/core/Statistics.h>
#include <rtabmap/core/Link.h>
#include <rtabmap/core/Optimizer.h>
#include <rtabmap/utilite/ULogger.h>
#include <opencv2/imgcodecs.hpp>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <tuple>
#include <set>
#include <iomanip>
#include <iostream>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
#include <sys/stat.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>

using namespace rtabmap;

#ifdef RTABMAP_WIFI_GATE
namespace rtabmap { extern bool (*g_loopGate)(int, double, int, double, float, bool); }
#endif

struct Sig { bool available = false; std::unordered_map<std::string, double> rssi; };
struct Decision { bool admit = true; const char* reason = "no_evidence"; int common = -1; double mae = 0; int nq = 0, nc = 0; };

// the paper's rule; g2 adds the disjoint rule. tau_k = 6 dB only labels the log.
static Decision evaluate(const Sig& q, const Sig& c, bool disjoint)
{
    Decision d;
    if (!q.available || !c.available) return d;
    d.nq = q.rssi.size(); d.nc = c.rssi.size(); d.common = 0;
    double total = 0;
    for (const auto& kv : q.rssi) {
        auto i = c.rssi.find(kv.first);
        if (i != c.rssi.end()) { ++d.common; total += std::fabs(kv.second - i->second); }
    }
    if (d.common > 0) d.mae = total / d.common;
    if (d.common >= 20) {
        if (d.mae >= 12.0) { d.admit = false; d.reason = "rssi_mae_at_or_above_reject"; }
        else d.reason = d.mae <= 6.0 ? "retain" : "between_thresholds";
    } else if (disjoint && d.nq >= 20 && d.nc >= 20) { d.admit = false; d.reason = "disjoint_bssid_sets"; }
    else d.reason = "insufficient_common_bssids";
    return d;
}

static std::vector<std::vector<Sig>> gAllSigs;
static std::map<double, const Sig*> gFrameSig;

static void loadWifi(const std::string& dir)
{
    std::ifstream f(dir + "/wifi.txt");
    if (!f) { std::cerr << "no wifi.txt in " << dir << "\n"; exit(2); }
    std::string tag; size_t nf, ns;
    f >> tag >> nf;
    std::vector<std::pair<double, unsigned>> fr(nf);
    for (auto& p : fr) f >> p.first >> p.second;
    f >> tag >> ns;
    gAllSigs.emplace_back(ns);
    auto& sigs = gAllSigs.back();
    for (size_t i = 0; i < ns; ++i) {
        size_t idx, k; int av; f >> idx >> av >> k;
        sigs[idx].available = av;
        for (size_t j = 0; j < k; ++j) { std::string b; double v; f >> b >> v; sigs[idx].rssi[b] = v; }
    }
    for (auto& p : fr) gFrameSig[p.first] = &sigs.at(p.second);
}

static const Sig* sigOf(double t)
{
    auto i = gFrameSig.find(t);
    if (i == gFrameSig.end()) { std::cerr << std::setprecision(17) << "timestamp not in WiFi index: " << t << "\n"; exit(3); }
    return i->second;
}

static std::ofstream gGateLog;
static std::string gMode = "off";
static double gGateUs = 0; static long gGateN = 0;
static std::ofstream gCascLog;

// the Doppelgangers++ score of a pair, from dpp_server.py on localhost (DPP_PORT); no silent fallback: the run ends if the server cannot answer
static double askDpp(double qt, double ct)
{
    static int fd = -1;
    if (fd < 0) {
        const char* port = std::getenv("DPP_PORT");
        char* end = nullptr;
        const long value = port ? std::strtol(port, &end, 10) : 0;
        if (!port || *end || value < 1 || value > 65535) {
            std::cerr << "cascade mode requires DPP_PORT in 1..65535\n";
            exit(4);
        }
        fd = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in a{}; a.sin_family = AF_INET; a.sin_port = htons(value); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (connect(fd, (sockaddr*)&a, sizeof(a)) != 0) { std::cerr << "cannot reach dpp server\n"; exit(4); }
    }
    char buf[128]; int n = snprintf(buf, sizeof(buf), "%.17g %.17g\n", qt, ct);
    if (write(fd, buf, n) != n) exit(4);
    std::string line; char ch;
    while (read(fd, &ch, 1) == 1 && ch != '\n') line += ch;
    if (line.empty()) { std::cerr << "dpp server closed\n"; exit(4); }
    char* end = nullptr;
    const double p = std::strtod(line.c_str(), &end);
    if (end == line.c_str() || *end || !std::isfinite(p) || p < 0 || p > 1) {
        std::cerr << "DPP server did not return a valid image-pair score\n";
        exit(4);
    }
    return p;
}

#ifdef RTABMAP_WIFI_GATE
static bool gateCallback(int qid, double qt, int cid, double ct, float value, bool above)
{
    auto t0 = std::chrono::steady_clock::now();
    bool disjoint = gMode != "g1";
    Decision d = evaluate(*sigOf(qt), *sigOf(ct), disjoint);
    double us = std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - t0).count();
    gGateUs += us; ++gGateN;
    Decision g1 = evaluate(*sigOf(qt), *sigOf(ct), false), g2 = evaluate(*sigOf(qt), *sigOf(ct), true);
    bool admit = gMode == "off" ? true : d.admit;
    if (gMode == "casc" && above) {    // cascade: G2 where it has radio evidence; only otherwise ask Doppelgangers++ (threshold 0.8, its authors' default)
        bool evidence = g2.common >= 20 || (g2.nq >= 20 && g2.nc >= 20);
        if (!evidence) {
            double p = askDpp(qt, ct);
            admit = p >= 0.8;
            gCascLog << std::setprecision(17) << qt << ',' << ct << ',' << std::setprecision(6) << p << ',' << admit << '\n';
        }
    }
    gGateLog << qid << ',' << std::setprecision(17) << qt << ',' << cid << ',' << ct << ',' << std::setprecision(6) << value << ','
             << above << ',' << d.common << ',' << d.nq << ',' << d.nc << ',' << d.mae << ',' << g1.admit << ',' << g2.admit << ','
             << g2.reason << ',' << admit << ',' << us << '\n';
    return admit;
}
#endif

static std::map<std::string, std::string> argsOf(int argc, char** argv)
{
    std::map<std::string, std::string> a;
    for (int i = 1; i + 1 < argc; i += 2) a[argv[i]] = argv[i + 1];
    return a;
}

static std::vector<std::string> split(const std::string& s)
{
    std::vector<std::string> v; std::stringstream ss(s); std::string x;
    while (std::getline(ss, x, ',')) if (!x.empty()) v.push_back(x);
    return v;
}

struct OdomRow { double t; bool valid; float m[12]; double linVar, angVar; };

int main(int argc, char** argv)
{
    auto a = argsOf(argc, argv);
    auto sessions = split(a["--sessions"]);
    if (sessions.empty()) { std::cerr << "--sessions required\n"; return 2; }
    for (auto& s : sessions) loadWifi(s);
    for (auto& s : split(a["--wifi-extra"])) loadWifi(s);

    if (a.count("--test-gate")) {   // lines: q_ts c_ts common g2_admit
        std::ifstream f(a["--test-gate"]);
        double q, c; int common, admit; long n = 0, bad = 0;
        while (f >> q >> c >> common >> admit) {
            Decision d = evaluate(*sigOf(q), *sigOf(c), true);
            ++n; if (int(d.admit) != admit || d.common != common) { ++bad; if (bad < 10) std::cout << "DIFF " << std::setprecision(17) << q << ' ' << c << ' ' << d.common << '/' << common << ' ' << d.admit << '/' << admit << "\n"; }
        }
        std::cout << "gate test: " << n << " vectors, " << bad << " differences\n";
        return bad || !n ? 1 : 0;
    }

    const std::string out = a["--out"];
    if (out.empty()) return 2;
    gMode = a.count("--mode") ? a["--mode"] : "off";
    if (gMode != "off" && gMode != "g1" && gMode != "g2" && gMode != "casc") {
        std::cerr << "mode must be off, g1, g2 or casc\n"; return 2;
    }
#ifndef RTABMAP_WIFI_GATE
    if (gMode != "off") { std::cerr << "stock library: mode must be off\n"; return 2; }
#endif
    if (mkdir(out.c_str(), 0755) != 0) { std::cerr << "output exists or cannot be created: " << out << "\n"; return 2; }
    bool binData = !a.count("--bin-data") || a["--bin-data"] == "1";

    ParametersMap p;
    p[Parameters::kRtabmapDetectionRate()] = "0";            // SLAM frame selection is done here, by timestamp
    p[Parameters::kRtabmapTimeThr()] = "0";
    p[Parameters::kRtabmapMemoryThr()] = "0";
    p[Parameters::kRGBDCreateOccupancyGrid()] = "false";
    p[Parameters::kMemUseOdomFeatures()] = "false";           // nodes extract their own features, also with cached odometry
    p[Parameters::kMemInitWMWithAllNodes()] = "true";         // multi-session: all earlier nodes are loop candidates
    p[Parameters::kMemBinDataKept()] = binData ? "true" : "false";
    p[Parameters::kOdomResetCountdown()] = "1";               // tracking lost: restart odometry, RTAB-Map opens a new map id
    p[Parameters::kOdomStrategy()] = "0";                     // F2M

    double period = 1.0, phase = 0;
    if (a.count("--phase")) { int k, n; char s; std::stringstream(a["--phase"]) >> k >> s >> n; phase = double(k) / n * period; }
    bool useCache = a.count("--odom") && a["--odom"] == "cache";

#ifdef RTABMAP_WIFI_GATE
    if (gMode == "casc") { gCascLog.open(out + "/casc_log.csv"); gCascLog << "q_stamp,c_stamp,p_true,admit\n"; }
    gGateLog.open(out + "/query_log.csv");
    gGateLog << "qid,q_stamp,cid,c_stamp,value,above_thr,common,nq,nc,mae,g1_admit,g2_admit,g2_reason,admit,us\n";
    g_loopGate = gateCallback;
#endif
    ULogger::setType(ULogger::kTypeNoLog);

    const std::string db = out + "/map.db";
    if (a.count("--init-db")) {
        std::ifstream src(a["--init-db"], std::ios::binary); std::ofstream dst(db, std::ios::binary);
        if (!src) { std::cerr << "no base db\n"; return 2; }
        dst << src.rdbuf();
    }
    auto wall0 = std::chrono::steady_clock::now();
    Rtabmap rtabmap;
    rtabmap.init(p, db);

    std::ofstream plog(out + "/process_log.csv");
    plog << "session,node,stamp,loop_id,prox_id,hyp_id,hyp_value,rejected,inliers,ms\n";
    long lost = 0, fed = 0, frames = 0;

    for (size_t si = 0; si < sessions.size(); ++si) {
        const std::string& dir = sessions[si];
        if (si > 0 || a.count("--init-db")) rtabmap.triggerNewMap();
        double fx, fy, cx, cy, df;
        { std::ifstream c(dir + "/camera.txt"); c >> fx >> fy >> cx >> cy >> df; }
        CameraModel model(fx, fy, cx, cy, CameraModel::opticalRotation(), 0, cv::Size(640, 480));

        std::vector<OdomRow> cache;
        const std::string cacheFile = dir + "/odom_cache.txt";
        std::ofstream cacheOut;
        if (useCache) {
            std::ifstream c(cacheFile);
            if (!c) { std::cerr << "no odom cache " << cacheFile << "\n"; return 2; }
            OdomRow r; int v;
            while (c >> r.t >> v) { r.valid = v; for (float& x : r.m) c >> x; c >> r.linVar >> r.angVar; cache.push_back(r); }
        } else if (a.count("--write-odom-cache")) {
            cacheOut.open(cacheFile + ".tmp"); cacheOut << std::setprecision(17);
        }
        std::unique_ptr<Odometry> odom;
        if (!useCache) odom.reset(Odometry::create(p));

        std::ifstream ff(dir + "/frames.txt");
        double t; std::string rgbPath, depthPath;
        double nextT = -1, t0 = -1, maxLin = 0, maxAng = 0;
        size_t idx = 0; bool wasIdentityOk = false; int id = 0;
        while (ff >> t >> rgbPath >> depthPath) {
            ++frames;
            if (t0 < 0) { t0 = t; nextT = t0 + phase; }
            Transform pose; double linVar = 0, angVar = 0;
            cv::Mat rgb, depth;
            if (useCache) {
                if (idx >= cache.size() || cache[idx].t != t) { std::cerr << "odom cache mismatch\n"; return 2; }
                const OdomRow& r = cache[idx];
                if (r.valid) pose = Transform(r.m[0], r.m[1], r.m[2], r.m[3], r.m[4], r.m[5], r.m[6], r.m[7], r.m[8], r.m[9], r.m[10], r.m[11]);
                linVar = r.linVar; angVar = r.angVar;
            } else {
                rgb = cv::imread(rgbPath, cv::IMREAD_COLOR); depth = cv::imread(depthPath, cv::IMREAD_UNCHANGED);
                SensorData d(rgb, depth, model, ++id, t);
                OdometryInfo info;
                pose = odom->process(d, &info);
                if (!info.reg.covariance.empty()) { linVar = info.reg.covariance.at<double>(0, 0); angVar = info.reg.covariance.at<double>(5, 5); }
                if (cacheOut.is_open()) {
                    cacheOut << t << ' ' << int(!pose.isNull());
                    const float* m = pose.isNull() ? nullptr : pose.data();
                    for (int k = 0; k < 12; ++k) cacheOut << ' ' << (m ? m[k] : 0.f);
                    cacheOut << ' ' << linVar << ' ' << angVar << '\n';
                }
            }
            ++idx;
            if (pose.isNull()) { ++lost; wasIdentityOk = false; continue; }
            maxLin = std::max(maxLin, linVar); maxAng = std::max(maxAng, angVar);
            bool reset = pose.isIdentity() && idx > 1 && !wasIdentityOk;    // first pose after an odometry reset: must reach RTAB-Map
            wasIdentityOk = pose.isIdentity();
            if (t < nextT && !reset) continue;
            while (nextT <= t) nextT += period;
            if (rgb.empty()) { rgb = cv::imread(rgbPath, cv::IMREAD_COLOR); depth = cv::imread(depthPath, cv::IMREAD_UNCHANGED); }
            SensorData d(rgb, depth, model, 0, t);
            cv::Mat cov = cv::Mat::eye(6, 6, CV_64FC1);
            for (int k = 0; k < 3; ++k) { cov.at<double>(k, k) = maxLin > 0 ? maxLin : 1e-4; cov.at<double>(k + 3, k + 3) = maxAng > 0 ? maxAng : 1e-4; }
            maxLin = maxAng = 0;
            auto t1 = std::chrono::steady_clock::now();
            bool added = rtabmap.process(d, pose, cov);
            double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t1).count();
            if (added) {
                ++fed;
                const Statistics& s = rtabmap.getStatistics();
                const auto& m = s.data();
                auto val = [&m](const std::string& k) { auto i = m.find(k); return i == m.end() ? 0.f : i->second; };
                plog << si << ',' << s.refImageId() << ',' << std::setprecision(17) << t << ',' << s.loopClosureId() << ',' << s.proximityDetectionId() << ','
                     << std::setprecision(6) << val(Statistics::kLoopHighest_hypothesis_id()) << ',' << val(Statistics::kLoopHighest_hypothesis_value()) << ','
                     << val(Statistics::kLoopRejectedHypothesis()) << ',' << val(Statistics::kLoopVisual_inliers()) << ',' << ms << '\n';
            }
        }
        if (cacheOut.is_open()) { cacheOut.close(); rename((cacheFile + ".tmp").c_str(), cacheFile.c_str()); }
    }

    std::map<int, Transform> poses; std::multimap<int, Link> links;
    rtabmap.getGraph(poses, links, true, true);
    auto info = [&rtabmap](int id, double& st, int& mapId) {
        Transform o, g; int w; std::string l; std::vector<float> v; GPS gps; EnvSensors e;
        return rtabmap.getMemory()->getNodeInfo(id, o, mapId, w, l, st, g, v, gps, e, true);
    };
    { std::ofstream f(out + "/poses.csv"); f << "id,stamp,map,x,y,z,qx,qy,qz,qw\n"; f << std::setprecision(17);
      for (auto& kv : poses) { double st = 0; int mp = -1; info(kv.first, st, mp);
          Eigen::Quaternionf q = kv.second.getQuaternionf();
          f << kv.first << ',' << st << ',' << mp << ',' << kv.second.x() << ',' << kv.second.y() << ',' << kv.second.z() << ',' << q.x() << ',' << q.y() << ',' << q.z() << ',' << q.w() << '\n'; } }
    { std::ofstream f(out + "/constraints.csv"); f << "from,to,type,from_stamp,to_stamp,from_map,to_map,tx,ty,tz\n"; f << std::setprecision(17);
      for (auto& kv : links) { const Link& k = kv.second; if (k.type() == Link::kNeighbor || k.type() == Link::kNeighborMerged) continue;
          double s1 = 0, s2 = 0; int m1 = -1, m2 = -1; info(k.from(), s1, m1); info(k.to(), s2, m2);
          f << k.from() << ',' << k.to() << ',' << int(k.type()) << ',' << s1 << ',' << s2 << ',' << m1 << ',' << m2 << ',' << k.transform().x() << ',' << k.transform().y() << ',' << k.transform().z() << '\n'; } }
    if (a.count("--all-graph")) {   // every connected component, also those not linked to the last node
        const Memory* mem = rtabmap.getMemory();
        std::multimap<int, Link> all = mem->getAllLinks(true, true, false);
        std::map<int, int> up;
        std::function<int(int)> find = [&](int x) { auto i = up.find(x); if (i == up.end()) { up[x] = x; return x; } return i->second == x ? x : (i->second = find(i->second)); };
        std::set<int> ids = mem->getAllSignatureIds();
        for (int id : ids) find(id);
        for (auto& kv : all) up[find(kv.second.from())] = find(kv.second.to());
        std::map<int, std::vector<int>> comps;
        for (int id : ids) comps[find(id)].push_back(id);
        std::ofstream fp(out + "/all_poses.csv"), fl(out + "/all_links.csv");
        fp << "id,stamp,map,comp,x,y,z,qx,qy,qz,qw\n" << std::setprecision(17);
        fl << "from,to,type,from_stamp,to_stamp,from_map,to_map,tx,ty,tz\n" << std::setprecision(17);
        std::map<int, double> stamp; std::map<int, int> mapOf; std::map<int, Transform> odomP;
        for (int id : ids) { Transform o, g; int w, mp; std::string l; double st; std::vector<float> v; GPS gps; EnvSensors e;
            mem->getNodeInfo(id, o, mp, w, l, st, g, v, gps, e, true); stamp[id] = st; mapOf[id] = mp; odomP[id] = o; }
        std::set<std::pair<int, int>> seen;
        for (auto& kv : all) { const Link& k = kv.second; if (k.type() == Link::kNeighbor || k.type() == Link::kNeighborMerged) continue;
            auto key = std::make_pair(std::min(k.from(), k.to()), std::max(k.from(), k.to()) * 16 + int(k.type())); if (!seen.insert(key).second) continue;
            fl << k.from() << ',' << k.to() << ',' << int(k.type()) << ',' << stamp[k.from()] << ',' << stamp[k.to()] << ',' << mapOf[k.from()] << ',' << mapOf[k.to()] << ',' << k.transform().x() << ',' << k.transform().y() << ',' << k.transform().z() << '\n'; }
        std::unique_ptr<Optimizer> opt(Optimizer::create(p));
        int ci = 0;
        for (auto& c : comps) {
            std::set<int> in(c.second.begin(), c.second.end());
            std::map<int, Transform> ps; for (int id : c.second) ps[id] = odomP[id];
            std::multimap<int, Link> ls;
            std::set<std::tuple<int, int, int>> once;
            for (auto& kv : all) { const Link& k = kv.second;
                if (in.count(k.from()) && in.count(k.to()) && once.insert(std::make_tuple(std::min(k.from(), k.to()), std::max(k.from(), k.to()), int(k.type()))).second) ls.insert(kv); }
            std::map<int, Transform> res = c.second.size() > 1 ? opt->optimize(c.second.back(), ps, ls) : ps;
            if (res.empty()) res = ps;
            for (auto& kv : res) { Eigen::Quaternionf q = kv.second.getQuaternionf();
                fp << kv.first << ',' << stamp[kv.first] << ',' << mapOf[kv.first] << ',' << ci << ',' << kv.second.x() << ',' << kv.second.y() << ',' << kv.second.z() << ',' << q.x() << ',' << q.y() << ',' << q.z() << ',' << q.w() << '\n'; }
            ++ci;
        }
    }
    rtabmap.close(true);
    double wall = std::chrono::duration<double>(std::chrono::steady_clock::now() - wall0).count();
    { std::ofstream f(out + "/run.json");
      f << "{\"mode\":\"" << gMode << "\",\"frames\":" << frames << ",\"nodes_fed\":" << fed << ",\"odom_lost\":" << lost
        << ",\"phase\":" << phase << ",\"cached_odom\":" << useCache << ",\"bin_data\":" << binData << ",\"wall_s\":" << wall
        << ",\"gate_n\":" << gGateN << ",\"gate_us_mean\":" << (gGateN ? gGateUs / gGateN : 0.0) << ",\"exit\":0}\n"; }
    if (a.count("--keep-db") && a["--keep-db"] == "0") remove(db.c_str());
    return 0;
}
