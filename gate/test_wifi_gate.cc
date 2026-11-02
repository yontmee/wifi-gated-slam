#include "wifi_gate.h"
#include <iostream>
using namespace stella_vslam::wifi_experiment;
static void require(bool b,const char* s){if(!b)throw std::runtime_error(s);}
int main(int argc,char** argv){try{
    Signature a{true,"available","fixture",0,{}},b=a;
    for(int i=0;i<25;++i){a.rssi[std::to_string(i)]=-60;b.rssi[std::to_string(i)]=-66;}
    require(evaluate(a,b).state=="retain","keep boundary");for(auto& p:b.rssi)p.second=-69;
    require(evaluate(a,b).state=="insufficient"&&evaluate(a,b).admit,"uncertainty fail open");
    for(auto& p:b.rssi)p.second=-72;require(!evaluate(a,b).admit,"reject boundary");
    b.available=false;b.reason="no_past_scan";require(evaluate(a,b).admit,"missing scan fail open");
    b=a;b.rssi.clear();require(evaluate(a,b).admit,"missing AP fail open");
    // v2 low-overlap rule
    {Signature p{true,"available","fixture",0,{}},r=p;
     for(int i=0;i<30;++i){p.rssi["p"+std::to_string(i)]=-60;r.rssi["r"+std::to_string(i)]=-60;}
     for(int i=0;i<19;++i)r.rssi["p"+std::to_string(i)]=-60;
     require(evaluate(p,r).admit&&evaluate(p,r).state=="insufficient","rule off by default");
     auto d=evaluate(p,r,6.,12.,20,true);require(!d.admit&&d.reason=="disjoint_bssid_sets","disjoint reject");
     r.rssi["p19"]=-60;require(evaluate(p,r,6.,12.,20,true).state=="retain","20 common -> normal rule");
     Signature s{true,"available","fixture",0,{}};for(int i=0;i<19;++i)s.rssi["s"+std::to_string(i)]=-60;
     require(evaluate(p,s,6.,12.,20,true).admit,"small scan fail open");
     Signature m=p;m.available=false;m.reason="no_past_scan";require(evaluate(p,m,6.,12.,20,true).admit,"missing scan fail open");
     unsetenv("STELLA_WIFI_DISJOINT");require(!disjoint_rule(),"env unset");
     setenv("STELLA_WIFI_DISJOINT","1",1);require(disjoint_rule(),"env 1");
     setenv("STELLA_WIFI_DISJOINT","x",1);bool t=false;try{disjoint_rule();}catch(const std::exception&){t=true;}require(t,"env invalid");
     unsetenv("STELLA_WIFI_DISJOINT");}
    setenv("STELLA_WIFI_MODE","off",1);require(mode()=="off","off mode");
    if(argc!=2)throw std::runtime_error("Need real data JSON");Data data(argv[1]);
    std::ifstream f(argv[1]);json j;f>>j;unsigned n=0;
    for(const auto& x:j.at("expected")){
        auto d=data.pair(x.at("q").get<double>(),x.at("c").get<double>());
        require(d.state==x.at("decision").get<std::string>(),"Python/C++ decision mismatch");
        require(d.reason==x.at("reason").get<std::string>(),"Python/C++ reason mismatch");
        require(d.admit==x.at("admit").get<bool>(),"Python/C++ admit mismatch");
        if(!x.at("common").is_null())require(d.common==x.at("common").get<int>(),"common count mismatch");
        if(!x.at("mae").is_null())require(std::abs(d.mae-x.at("mae").get<double>())<1e-10,"RSSI score mismatch");++n;
    }
    // with the rule on, genuine pairs change only where both scans are rich and share < 20 BSSIDs
    setenv("STELLA_WIFI_DISJOINT","1",1);unsigned changed=0;
    for(const auto& x:j.at("expected")){
        double q=x.at("q").get<double>(),c=x.at("c").get<double>();auto d=data.pair(q,c);
        const auto& sq=data.signatures.at(data.frame(q).signature);const auto& sc=data.signatures.at(data.frame(c).signature);
        bool rule=sq.available&&sc.available&&d.common>=0&&d.common<20&&sq.rssi.size()>=20&&sc.rssi.size()>=20;
        if(rule){require(!d.admit&&d.reason=="disjoint_bssid_sets","rule pair not rejected");++changed;}
        else require(d.state==x.at("decision").get<std::string>()&&d.admit==x.at("admit").get<bool>(),"rule changed a non-rule pair");
    }
    unsetenv("STELLA_WIFI_DISJOINT");
    std::cout<<"DISJOINT RULE: "<<changed<<" of "<<n<<" genuine pairs newly rejected; all others unchanged\n";
    bool threw=false;try{data.frame(-1);}catch(const std::exception&){threw=true;}require(threw,"unknown timestamp must fail");
    std::cout<<"GATE TEST OK: synthetic boundary/missing/off checks + "<<n<<" genuine Python/C++ pairs; "<<data.frames.size()<<" exact frame timestamps\n";
    return 0;
}catch(const std::exception& e){std::cerr<<"ERROR: "<<e.what()<<'\n';return 1;}}
