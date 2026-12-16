#!/usr/bin/env bash
# Build against the unpacked Microsoft.NETFramework.ReferenceAssemblies.net48
# and Microsoft.Web.WebView2 NuGet packages. No SDK is needed on the target.
set -euo pipefail
if (( $# < 2 || $# > 3 )); then
    echo "Usage: $0 NATIVE_DIR OUTPUT_DIR [ICON.ico]" >&2
    exit 2
fi
native=$1
out=$2
source_dir=$(cd "$(dirname "$0")" && pwd)
refs="$native/net48/build/.NETFramework/v4.8"
web="$native/webview2"
managed="$web/lib/net462"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
compiler=$(dotnet --list-sdks | awk '/^8\./ {
    version=$1; sub(/^[^[]*\[/,""); sub(/\]$/,""); path=$0 "/" version "/Roslyn/bincore/csc.dll"
} END {print path}')
if [[ ! -f "$compiler" ]]; then
    echo "Install the .NET 8 SDK to build the Windows desktop shell." >&2
    exit 1
fi
mkdir -p "$out"
flags=()
if (( $# == 3 )); then flags+=("/win32icon:$3"); fi
for assembly in mscorlib System System.Core System.Drawing System.Windows.Forms; do
    flags+=("/reference:$refs/$assembly.dll")
done
for assembly in Core WinForms; do
    flags+=("/reference:$managed/Microsoft.Web.WebView2.$assembly.dll")
done
dotnet "$compiler" /nologo /noconfig /nostdlib+ /target:winexe /platform:x64 \
    /deterministic+ /optimize+ /utf8output /codepage:65001 "/out:$out/openDEO.exe" \
    "${flags[@]}" "$source_dir/Windows.cs"
cp "$managed/Microsoft.Web.WebView2.Core.dll" "$managed/Microsoft.Web.WebView2.WinForms.dll" \
   "$web/runtimes/win-x64/native/WebView2Loader.dll" "$out/"
for info in LICENSE NOTICE; do
    cp "$web/$info.txt" "$out/WebView2-$info.txt"
done
