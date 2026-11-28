cmake_minimum_required(VERSION 3.16)
project(wifi_rtabmap_replay LANGUAGES CXX)

option(RTABMAP_WIFI_GATE "Use the patched RTAB-Map library" ON)
find_package(RTABMap 0.24.2 EXACT REQUIRED COMPONENTS core utilite)
find_package(OpenCV 4 REQUIRED COMPONENTS core imgcodecs imgproc)

add_executable(rtab_replay rtab_replay.cpp)
target_compile_features(rtab_replay PRIVATE cxx_std_17)
target_link_libraries(rtab_replay PRIVATE rtabmap::core rtabmap::utilite ${OpenCV_LIBS})
if(RTABMAP_WIFI_GATE)
    target_compile_definitions(rtab_replay PRIVATE RTABMAP_WIFI_GATE)
endif()
