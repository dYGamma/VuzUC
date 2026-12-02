@echo off
setlocal
pushd "%~dp02_prototip\plcsynth_prototype" || exit /b 1
python -m plcsynth gui
set "gui_exit=%errorlevel%"
popd
if not "%gui_exit%"=="0" pause
exit /b %gui_exit%
