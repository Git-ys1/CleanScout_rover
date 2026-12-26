cmake_minimum_required(VERSION 3.21)

if(NOT EXISTS "$ENV{XMOS_CMAKE_PATH}/xcommon.cmake")
    message(FATAL_ERROR "Open an XMOS XTC Tools shell (15.3.1 or later) before configuring this project.")
endif()
include("$ENV{XMOS_CMAKE_PATH}/xcommon.cmake")
project(xvf3800_uart_capture)

set(APP_HW_TARGET ReSpeaker-XVF3800-QF60B.xn)
set(XMOS_SANDBOX_DIR "${CMAKE_BINARY_DIR}/deps" CACHE PATH "Directory for XMOS source dependencies")
set(APP_INCLUDES ..)
set(APP_C_SRCS ../xvf_pcm_frame.c)
set(APP_XC_SRCS src/main.xc ../xvf_uart_tx.xc)
set(APP_COMPILER_FLAGS
    -Os -report
    -DMIC_ARRAY_CONFIG_MIC_COUNT=4
    -DMIC_ARRAY_CONFIG_MIC_IN_COUNT=8
    -DMIC_ARRAY_CONFIG_SAMPLES_PER_FRAME=160
    -DMIC_ARRAY_CONFIG_USE_PDM_ISR=0)
set(APP_DEPENDENT_MODULES
    "lib_mic_array(7.2.0)"
    "lib_sw_pll(2.5.0)"
    "lib_uart(3.2.0)")

option(XVF_ENABLE_PLAYBACK "Accept local speaker audio over I2C4" OFF)
if(XVF_ENABLE_PLAYBACK)
    list(APPEND APP_C_SRCS src/playback_buffer.c)
    list(APPEND APP_XC_SRCS src/playback.xc)
    list(APPEND APP_COMPILER_FLAGS -DXVF_ENABLE_PLAYBACK -DXVF_XCORE_LOCK)
    list(APPEND APP_DEPENDENT_MODULES "lib_i2c(6.4.0)" "lib_i2s(6.0.0)")
endif()

XMOS_REGISTER_APP()
