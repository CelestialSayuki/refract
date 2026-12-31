#!/bin/sh
# 每次用户登录（com.refract.session）：给之后打开的程序关掉 JIT，选好内置扬声器和麦克风
launchctl setenv JavaScriptCoreUseJIT 0; launchctl setenv GIGACAGE_ENABLED 0
sleep 5
# coreaudiod 可能过几秒才列出设备
for i in 1 2 3 4 5; do /usr/bin/python /Library/Refract/startup/audio_defaults.py && break; sleep 3; done
