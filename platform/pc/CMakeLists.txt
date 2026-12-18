# DaisyVizz PC-host bouwen (Windows, macOS, Linux):
#   cmake -S platform/pc -B build/pc -DCMAKE_BUILD_TYPE=Release
#   cmake --build build/pc --config Release
# CMake haalt miniaudio (de geluidskaart) op van GitHub. Opties:
#   -DDAISYVIZZ_AUDIO=OFF          zonder geluidskaart (alleen --audio none), dan is er niets op te halen
#   -DDAISYSP_DIR=/pad/naar/DaisySP  met de DaisySP-nodes (zoals -DNG_DAISYSP op de Seed)
#   -DMINIAUDIO_DIR=/pad           een eigen kopie van miniaudio (map met miniaudio.h) in plaats van ophalen
cmake_minimum_required(VERSION 3.14)
project(daisyvizz_host CXX)

set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

option(DAISYVIZZ_AUDIO "geluidskaart via miniaudio" ON)
set(DAISYSP_DIR "" CACHE PATH "DaisySP-bron (map met Source/daisysp.h); leeg = zonder DaisySP")
set(MINIAUDIO_DIR "" CACHE PATH "map met miniaudio.h; leeg = ophalen van GitHub")

set(CORE ${CMAKE_CURRENT_SOURCE_DIR}/../../core)
add_executable(daisyvizz-host host_main.cpp ${CORE}/NodeGraph.cpp)
target_include_directories(daisyvizz-host PRIVATE ${CORE})

find_package(Threads REQUIRED)
target_link_libraries(daisyvizz-host PRIVATE Threads::Threads)
if(WIN32)
  target_link_libraries(daisyvizz-host PRIVATE ws2_32)
endif()
if(MSVC)
  target_compile_options(daisyvizz-host PRIVATE /W3)
else()
  target_compile_options(daisyvizz-host PRIVATE -Wall -Wextra)
endif()

if(DAISYVIZZ_AUDIO)
  if(NOT MINIAUDIO_DIR)
    include(FetchContent)
    FetchContent_Declare(miniaudio
      GIT_REPOSITORY https://github.com/mackron/miniaudio.git
      GIT_TAG 0.11.25
      GIT_SHALLOW TRUE)
    FetchContent_GetProperties(miniaudio)
    if(NOT miniaudio_POPULATED)
      FetchContent_Populate(miniaudio)   # alleen de bron; miniaudio's eigen CMake bouwen we niet
    endif()
    set(MINIAUDIO_DIR ${miniaudio_SOURCE_DIR})
  endif()
  target_include_directories(daisyvizz-host SYSTEM PRIVATE ${MINIAUDIO_DIR})
  target_compile_definitions(daisyvizz-host PRIVATE NG_PC_MINIAUDIO)
  if(APPLE)
    target_link_libraries(daisyvizz-host PRIVATE "-framework CoreFoundation" "-framework CoreAudio" "-framework AudioToolbox")
  elseif(UNIX)
    target_link_libraries(daisyvizz-host PRIVATE ${CMAKE_DL_LIBS} m)   # miniaudio laadt ALSA/PulseAudio/JACK zelf
  endif()
endif()

if(DAISYSP_DIR)
  file(GLOB_RECURSE DSP_SRC ${DAISYSP_DIR}/Source/*.cpp)
  add_library(daisysp STATIC ${DSP_SRC})
  target_include_directories(daisysp PUBLIC ${DAISYSP_DIR}/Source ${DAISYSP_DIR}/Source/Utility)
  target_compile_definitions(daisysp PUBLIC _USE_MATH_DEFINES)
  target_sources(daisyvizz-host PRIVATE ${CORE}/NodeGraphDaisySP.cpp)
  target_compile_definitions(daisyvizz-host PRIVATE NG_DAISYSP)
  target_link_libraries(daisyvizz-host PRIVATE daisysp)
endif()
