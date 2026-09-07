cmake_minimum_required(VERSION 3.16)
project(XPlayer LANGUAGES C CXX)

include(CTest)
option(XQC_ENABLE_TESTING "Build XQUIC's own tests and examples" ON)
option(XPLAYER_DEBUG_LOG_ABR_DETAILS "Enable ABR detail logs" OFF)
option(XPLAYER_DEBUG_LOG_SMDP_DETAILS "Enable SMDP detail logs" OFF)
option(XPLAYER_DEBUG_LOG_PRELOAD_DETAILS "Enable preload detail logs" OFF)
option(XPLAYER_DEBUG_LOG_XQUIC_DETAILS "Enable XQUIC detail logs" OFF)

set(XPLAYER_XQUIC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/third_party/xquic"
    CACHE PATH "Pinned XQUIC source checkout")
if(NOT EXISTS "${XPLAYER_XQUIC_DIR}/CMakeLists.txt")
    message(FATAL_ERROR
        "XQUIC submodule missing: ${XPLAYER_XQUIC_DIR}. "
        "See README.md for anonymous dependency download instructions.")
endif()

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()
if(NOT SSL_TYPE)
    set(SSL_TYPE boringssl CACHE STRING "XQUIC TLS backend")
endif()
if(SSL_TYPE STREQUAL "boringssl" AND NOT SSL_PATH)
    set(SSL_PATH "${CMAKE_CURRENT_SOURCE_DIR}/third_party/xquic/third_party/boringssl"
        CACHE PATH "BoringSSL source and libraries")
endif()
if(SSL_TYPE STREQUAL "boringssl")
    set(xplayer_ssl_include "${SSL_INC_PATH}")
    if(NOT xplayer_ssl_include)
        set(xplayer_ssl_include "${SSL_PATH}/include")
    endif()
    if(NOT EXISTS "${xplayer_ssl_include}/openssl/ssl.h")
        message(FATAL_ERROR
            "BoringSSL source missing: ${xplayer_ssl_include}. "
            "See docs/development.md for dependency setup instructions, "
            "or configure an existing TLS backend.")
    endif()
endif()

add_subdirectory("${XPLAYER_XQUIC_DIR}" third_party/xquic)

# The player used to inherit these settings from the protocol's directory.
# Preserve them explicitly, including ABI-affecting feature definitions.
foreach(variable CMAKE_C_FLAGS CMAKE_C_FLAGS_DEBUG CMAKE_C_FLAGS_RELEASE
        SSL_LIB_PATH SSL_INC_PATH)
    get_directory_property(${variable} DIRECTORY "${XPLAYER_XQUIC_DIR}"
        DEFINITION ${variable})
endforeach()
get_directory_property(xquic_definitions DIRECTORY "${XPLAYER_XQUIC_DIR}"
    COMPILE_DEFINITIONS)
get_directory_property(xquic_options DIRECTORY "${XPLAYER_XQUIC_DIR}"
    COMPILE_OPTIONS)
add_compile_definitions(${xquic_definitions})
add_compile_options(${xquic_options})

list(APPEND CMAKE_MODULE_PATH "${XPLAYER_XQUIC_DIR}/cmake")
find_package(LibEvent 2.0.21 REQUIRED)
set(APP_DEPEND_LIBS xquic-static ${SSL_LIB_PATH} ${LIBEVENT_LIBRARY} m)
if(NOT WIN32)
    list(APPEND APP_DEPEND_LIBS dl stdc++ pthread)
else()
    set(GETOPT_SOURCES "${XPLAYER_XQUIC_DIR}/tests/getopt.c")
endif()
include_directories("${XPLAYER_XQUIC_DIR}"
    "${XPLAYER_XQUIC_DIR}/include" ${SSL_INC_PATH})

# The experiment server is needed even when XQUIC testing is disabled.
if(NOT TARGET demo_server)
    set(xquic_SOURCE_DIR "${XPLAYER_XQUIC_DIR}")
    add_subdirectory("${XPLAYER_XQUIC_DIR}/demo" demo)
endif()
foreach(target demo_client demo_server)
    set_target_properties(${target} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/demo")
endforeach()

# Keep executable paths stable for experiment scripts.
add_subdirectory(src player)
