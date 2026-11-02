#pragma once
// Observation only. No hook changes a score, ordering, threshold, or return value.
#include "stella_vslam/data/keyframe.h"
#include "stella_vslam/data/bow_vocabulary.h"
#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <map>
#include <mutex>
#include <stdexcept>

namespace stella_vslam { namespace baseline {
inline void record_keyframe(const std::shared_ptr<data::keyframe>& k) {
    const char* dir = std::getenv("STELLA_BASELINE_LOG_DIR");
    if (!dir) return;
    static std::mutex mutex;
    std::lock_guard<std::mutex> lock(mutex);
    std::ofstream out;
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.open(std::string(dir) + "/keyframes_created.csv", std::ios::app);
    const Mat44_t pose = k->get_pose_wc();
    const Quat_t q(pose.block<3, 3>(0, 0));
    out << std::setprecision(17) << k->id_ << ',' << k->timestamp_ << ','
        << pose(0, 3) << ',' << pose(1, 3) << ',' << pose(2, 3) << ','
        << q.x() << ',' << q.y() << ',' << q.z() << ',' << q.w() << '\n';
    out.close();
}
struct pending_guard {
    std::atomic<unsigned>& count;
    explicit pending_guard(std::atomic<unsigned>& c) : count(c) {}
    ~pending_guard() { --count; }
};
struct row {
    std::shared_ptr<data::keyframe> candidate;
    double score = 0;
    unsigned rank = 0;
    int score_pass = 0, continuity = 0, geometry = 0, accepted = 0, inliers = -1;
    std::string stage = "graph_distance_or_connected";
};
struct trace {
    std::shared_ptr<data::keyframe> query;
    std::map<unsigned, row> rows;
    static trace& get() { static thread_local trace instance; return instance; }
    bool enabled() const { return query && std::getenv("STELLA_BASELINE_LOG_DIR"); }
    row& candidate(const std::shared_ptr<data::keyframe>& k) {
        auto& r = rows[k->id_]; r.candidate = k; return r;
    }
    void stage(const std::shared_ptr<data::keyframe>& k, const std::string& s, int n = -1) {
        if (!enabled()) return;
        auto& r = candidate(k); r.stage = s;
        if (n >= 0) r.inliers = n;
    }
    void rank(data::bow_vocabulary* vocab, const data::bow_vector& vec) {
        if (!enabled()) return;
        std::vector<row*> sorted;
        for (auto& p : rows) {
            p.second.score = data::bow_vocabulary_util::score(vocab, vec, p.second.candidate->bow_vec_);
            sorted.push_back(&p.second);
        }
        std::sort(sorted.begin(), sorted.end(), [](const row* a, const row* b) {
            return a->score == b->score ? a->candidate->id_ < b->candidate->id_ : a->score > b->score;
        });
        for (unsigned i = 0; i < sorted.size(); ++i) sorted[i]->rank = i + 1;
    }
    void finish() {
        if (!enabled()) { rows.clear(); query.reset(); return; }
        static std::mutex mutex;
        std::lock_guard<std::mutex> lock(mutex);
        const std::string path = std::string(std::getenv("STELLA_BASELINE_LOG_DIR")) + "/loop_candidates.csv";
        std::ofstream out;
        out.exceptions(std::ios::failbit | std::ios::badbit);
        out.open(path, std::ios::app);
        for (const auto& p : rows) {
            const auto& r = p.second;
            out << std::setprecision(17) << query->id_ << ',' << query->timestamp_ << ','
                << r.candidate->id_ << ',' << r.candidate->timestamp_ << ',' << r.score << ',' << r.rank << ','
                << r.score_pass << ',' << r.continuity << ',' << r.geometry << ',';
            if (r.inliers >= 0) out << r.inliers;
            std::string stage = r.stage;
            if (stage == "geometry_not_evaluated") {
                bool selected = false;
                for (const auto& other : rows) selected = selected || other.second.geometry;
                stage = selected ? "not_evaluated_after_selection" : "not_evaluated_after_upstream_abort";
            }
            out << ',' << r.accepted << ',' << stage << '\n';
        }
        out.close(); rows.clear(); query.reset();
    }
};
struct query_guard {
    explicit query_guard(const std::shared_ptr<data::keyframe>& q) {
        auto& t = trace::get(); t.query = q; t.rows.clear();
    }
    ~query_guard() { trace::get().finish(); }
};
}} // namespace stella_vslam::baseline
