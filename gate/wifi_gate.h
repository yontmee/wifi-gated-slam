#pragma once
// Experimental veto only. Separate library build; baseline source/binary stays intact.
// v2: optional low-overlap rule (STELLA_WIFI_DISJOINT=1): if both scans hold >= minimum BSSIDs but share fewer than
// minimum, the places are judged different (e.g. another floor) and the candidate is rejected. Unset/0 = v1 behaviour.
// v3: the same veto can also be applied to relocalization candidates (STELLA_WIFI_RELOC=1, with mode filter); audit rows
// for those carry mode "reloc_filter". Audit writes are serialised (loop detector and tracker run in different threads).
#include <nlohmann/json.hpp>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <map>
#include <mutex>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace stella_vslam { namespace wifi_experiment {
using json=nlohmann::json;
inline std::string mode(){const char* p=std::getenv("STELLA_WIFI_MODE");std::string m=p?p:"off";
    if(m!="off"&&m!="observe"&&m!="filter")throw std::runtime_error("Invalid STELLA_WIFI_MODE");return m;}
struct Signature{bool available;std::string reason,scan_id;int64_t read_ns;std::map<std::string,double> rssi;};
struct Frame{int64_t ns;unsigned signature;};
struct Decision{std::string state,reason;bool admit=true;int common=-1;double mae=0;};
inline bool disjoint_rule(){const char* p=std::getenv("STELLA_WIFI_DISJOINT");std::string v=p?p:"0";
    if(v!="0"&&v!="1")throw std::runtime_error("Invalid STELLA_WIFI_DISJOINT");return v=="1";}
inline bool reloc_rule(){const char* p=std::getenv("STELLA_WIFI_RELOC");std::string v=p?p:"0";
    if(v!="0"&&v!="1")throw std::runtime_error("Invalid STELLA_WIFI_RELOC");return v=="1";}
inline Decision evaluate(const Signature& q,const Signature& c,double keep=6.,double reject=12.,unsigned minimum=20,bool disjoint=false){
    Decision d;
    if(!q.available||!c.available){d.state="insufficient";
        if(!q.available)d.reason="query_"+q.reason;
        if(!c.available)d.reason+=(d.reason.empty()?"":";")+std::string("candidate_")+c.reason;return d;}
    d.common=0;double total=0;
    for(const auto& kv:q.rssi){auto i=c.rssi.find(kv.first);if(i!=c.rssi.end()){++d.common;total+=std::abs(kv.second-i->second);}}
    if(d.common>0)d.mae=total/d.common;
    if(unsigned(d.common)<minimum){
        if(disjoint&&q.rssi.size()>=minimum&&c.rssi.size()>=minimum){d.state="reject";d.reason="disjoint_bssid_sets";d.admit=false;}
        else{d.state="insufficient";d.reason="insufficient_common_bssids";}}
    else if(d.mae<=keep){d.state="retain";d.reason="rssi_mae_at_or_below_keep";}
    else if(d.mae>=reject){d.state="reject";d.reason="rssi_mae_at_or_above_reject";d.admit=false;}
    else {d.state="insufficient";d.reason="rssi_between_thresholds";}
    return d;
}
struct Data{
    std::vector<Signature> signatures;std::map<double,Frame> frames;
    explicit Data(const std::string& path){
        std::ifstream f(path);if(!f)throw std::runtime_error("Cannot open WiFi data: "+path);json j;f>>j;
        if(j.at("schema").get<int>()!=1)throw std::runtime_error("Bad WiFi schema");
        const auto& c=j.at("config");
        if(c.at("keep_db")!=6||c.at("reject_db")!=12||c.at("min_common")!=20||c.at("max_read_age_s")!=3||c.at("max_observation_age_s")!=5)
            throw std::runtime_error("Unvalidated gate configuration");
        for(const auto& s:j.at("signatures")){
            Signature a;a.available=s.at("available").get<bool>();a.reason=s.at("reason").get<std::string>();
            a.scan_id=s.at("scan_id").get<std::string>();a.read_ns=std::stoll(s.at("read_ns").get<std::string>());
            a.rssi=s.at("rssi").get<std::map<std::string,double>>();
            for(const auto& kv:a.rssi)if(!std::isfinite(kv.second))throw std::runtime_error("Nonfinite RSSI");signatures.push_back(a);
        }
        for(const auto& a:j.at("frames")){
            double t=a.at(0).get<double>();Frame x{std::stoll(a.at(1).get<std::string>()),a.at(2).get<unsigned>()};
            if(x.signature>=signatures.size()||double(x.ns)/1e9!=t||!frames.emplace(t,x).second)throw std::runtime_error("Invalid WiFi frame timestamp/index");
            const auto& s=signatures.at(x.signature);
            if(s.read_ns>x.ns)throw std::runtime_error("Future WiFi scan used");
        }
    }
    const Frame& frame(double t)const{auto i=frames.find(t);if(i==frames.end())throw std::runtime_error("Timestamp absent from current-session WiFi index");return i->second;}
    Decision pair(double q,double c)const{return evaluate(signatures.at(frame(q).signature),signatures.at(frame(c).signature),6.,12.,20,disjoint_rule());}
};
struct Registry{
    Data data;std::ofstream audit;std::mutex mutex;
    Registry():data(required("STELLA_WIFI_DATA")){
        audit.exceptions(std::ios::failbit|std::ios::badbit);audit.open(required("STELLA_WIFI_AUDIT"),std::ios::app);
    }
    static std::string required(const char* name){const char* v=std::getenv(name);if(!v||!*v)throw std::runtime_error(std::string("Missing ")+name);return v;}
    static Registry& get(){static Registry registry;return registry;}
    bool apply(unsigned qid,double qt,unsigned cid,double ct,const std::string& m){
        const auto start=std::chrono::steady_clock::now();const auto& q=data.frame(qt);const auto& c=data.frame(ct);
        auto d=data.pair(qt,ct);const auto stop=std::chrono::steady_clock::now();
        bool admit=(m=="filter"||m=="reloc_filter")?d.admit:true;std::lock_guard<std::mutex> lock(mutex);
        audit<<qid<<','<<std::setprecision(17)<<qt<<','<<q.ns<<','<<cid<<','<<ct<<','<<c.ns<<','<<m<<','
             <<d.state<<','<<d.reason<<','<<admit<<','<<d.common<<',';
        if(d.common>0)audit<<d.mae;
        audit<<','<<std::chrono::duration<double,std::micro>(stop-start).count()<<'\n';audit.flush();return admit;
    }
};
}}
