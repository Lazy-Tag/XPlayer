### demo client/server ###

# Shared video, MPD, and MP4 parsing sources
set(VIDEO_SOURCES
        abr/xqc_abr_bandwidth_estimator.c
        abr/xqc_abr_util.c
        abr/xqc_abr_amphi.c
        abr/xqc_abr_dashlet_online.c
        abr/xqc_abr_deload_mpc.c
        abr/xqc_abr_gamora.c
        abr/xqc_abr_dashlet_mpc.c
        abr/xqc_abr_oracle.c
        abr/xqc_abr_throughput.c
        abr/xqc_abr_common.c
        video/xqc_video_buffer.c
        video/xqc_video_ctx.c
        video/xqc_video_switch_model.c
        xplayer/xplayer_init.c
        xplayer/xplayer_request.c
        xplayer/xplayer_idle_checker.c
        xplayer/xplayer_consumer.c
        xplayer/xplayer_user_ops.c
        util/xplayer_log.c
        util/xplayer_util.c
        parser/xqc_args.c
        parser/xqc_mpd.c
        parser/xqc_mp4_box.c
        parser/xqc_mp4_common.c
        parser/xqc_mp4_frag.c
        parser/xqc_mp4_index.c
        preload/xqc_preload.c
        preload/xqc_video_amphi.c
        preload/xqc_video_dashlet.c
        preload/xqc_video_deload.c
        preload/xqc_video_gamora.c
        preload/xqc_video_oracle.c
        allocation/xqc_smdp_abr.c
        allocation/xqc_smdp_allocation.c
        allocation/xqc_smdp_allocation_worker.c
        allocation/xqc_smdp_abr_cache.c
        allocation/xqc_smdp_candidate.c
        allocation/xqc_smdp_search.c
        allocation/xqc_smdp_eval.c
        allocation/xqc_smdp_memo.c
        allocation/xqc_smdp_opt.c
        allocation/xqc_smdp_state.c
        allocation/xqc_smdp_switch.c
        network/xqc_downloader.c
        network/xqc_request_queue.c
)

# Shared player sources
set(COMMON_SOURCES
        ${VIDEO_SOURCES}
)

# Windows dependencies, including getopt if needed
if(${CMAKE_SYSTEM_NAME} MATCHES "Windows")
    set(GETOPT_SOURCES ${GETOPT_SOURCES})
endif()

find_package(LibXml2 REQUIRED)

include_directories(
        "${CMAKE_SOURCE_DIR}/"
        "${CMAKE_SOURCE_DIR}/src"
        "${CMAKE_SOURCE_DIR}/src/xplayer"
        "${CMAKE_SOURCE_DIR}/src/util"
        "${CMAKE_SOURCE_DIR}/src/abr"
        "${CMAKE_SOURCE_DIR}/src/video"
        "${CMAKE_SOURCE_DIR}/src/parser"
        "${CMAKE_SOURCE_DIR}/src/preload"
        "${CMAKE_SOURCE_DIR}/src/network"
        "${CMAKE_SOURCE_DIR}/src/allocation"
        "${XPLAYER_XQUIC_DIR}/include"
        "${XPLAYER_XQUIC_DIR}"
        ${CMAKE_SOURCE_DIR}
        ${CUNIT_INCLUDE_DIRS}
        ${LIBEVENT_INCLUDE_DIR}
        ${LIBXML2_INCLUDE_DIR}
)

function(add_xplayer_executable target_name)
    add_executable(${target_name}
            ${COMMON_SOURCES}
            main.c
            ${GETOPT_SOURCES}
    )

    target_link_libraries(${target_name}
            ${ARGN}
            ${LIBXML2_LIBRARIES}
    )
endfunction()

set(PLAYER_DEBUG_DEPEND_LIBS xquic-static-debug)
foreach(depend_lib ${APP_DEPEND_LIBS})
    if(NOT depend_lib STREQUAL "xquic-static")
        list(APPEND PLAYER_DEBUG_DEPEND_LIBS ${depend_lib})
    endif()
endforeach()

add_xplayer_executable(player ${APP_DEPEND_LIBS})
add_xplayer_executable(player_debug ${PLAYER_DEBUG_DEPEND_LIBS})

if(CMAKE_C_COMPILER_ID MATCHES "MSVC")
    target_compile_options(player PRIVATE /O2)
    target_compile_options(player_debug PRIVATE /Od)
else()
    target_compile_options(player PRIVATE -O3)
    target_compile_options(player_debug PRIVATE -O0 -g -UNDEBUG)
endif()

target_compile_definitions(player PRIVATE NDEBUG)
target_compile_definitions(player_debug PRIVATE
        XPLAYER_DEBUG
        XPLAYER_DEBUG_LOG_ABR_DETAILS=$<BOOL:${XPLAYER_DEBUG_LOG_ABR_DETAILS}>
        XPLAYER_DEBUG_LOG_SMDP_DETAILS=$<BOOL:${XPLAYER_DEBUG_LOG_SMDP_DETAILS}>
        XPLAYER_DEBUG_LOG_PRELOAD_DETAILS=$<BOOL:${XPLAYER_DEBUG_LOG_PRELOAD_DETAILS}>
        XPLAYER_DEBUG_LOG_XQUIC_DETAILS=$<BOOL:${XPLAYER_DEBUG_LOG_XQUIC_DETAILS}>
)
add_dependencies(player player_debug)

add_executable(smdp_unit_test
        ${COMMON_SOURCES}
        allocation/xqc_smdp_unit_test.c
        ${GETOPT_SOURCES}
)

target_link_libraries(smdp_unit_test
        ${APP_DEPEND_LIBS}
        ${LIBXML2_LIBRARIES}
)

add_executable(video_ctx_unit_test
        ${COMMON_SOURCES}
        video/xqc_video_ctx_unit_test.c
        ${GETOPT_SOURCES}
)

target_link_libraries(video_ctx_unit_test
        ${APP_DEPEND_LIBS}
        ${LIBXML2_LIBRARIES}
)

add_executable(user_ops_unit_test
        xplayer/xplayer_user_ops.c
        xplayer/xplayer_user_ops_unit_test.c
)

add_executable(mp4_frag_unit_test
        parser/xqc_mp4_frag_unit_test.c
        parser/xqc_mp4_frag.c
        parser/xqc_mp4_box.c
        parser/xqc_mp4_common.c
)

if(BUILD_TESTING)
    foreach(target smdp_unit_test video_ctx_unit_test user_ops_unit_test
            mp4_frag_unit_test)
        add_test(NAME ${target} COMMAND ${target})
        set_tests_properties(${target} PROPERTIES LABELS xplayer)
    endforeach()
endif()
