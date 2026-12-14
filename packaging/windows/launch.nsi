; "CBL Stems.exe": the small program the Start menu and desktop shortcuts open.
; It starts packaging/launcher.py (installed as app\launcher.py) with the uv next to it,
; without a console window. Built by packaging/build.py.
Unicode true
Name "CBL Stems"
OutFile "${OUT}"
Icon "${ICON}"
RequestExecutionLevel user
SilentInstall silent
VIProductVersion "${VERSION4}"
VIAddVersionKey "ProductName" "CBL Stems"
VIAddVersionKey "FileDescription" "CBL Stems"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "CBL (non-commercial church use)"

Section
  ; Only uv's own Python builds: the same Python everywhere, whatever else is installed.
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_PYTHON_PREFERENCE", t "only-managed")i'
  ExecShell "open" '"$EXEDIR\uv.exe"' 'run --no-project --python 3.13 --quiet "$EXEDIR\app\launcher.py"' SW_HIDE
SectionEnd
