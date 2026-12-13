$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ff = (Get-ChildItem -Recurse -Filter ffmpeg-win*.exe (Join-Path $root 'test-results\defense-video\intro-runtime') | Select-Object -First 1 -ExpandProperty FullName)
$outDir = Join-Path $root 'output\video\second-video'
New-Item -ItemType Directory -Force $outDir | Out-Null
$work = Join-Path $outDir '_work'
New-Item -ItemType Directory -Force $work | Out-Null
$font = 'C:/Windows/Fonts/arialbd.ttf'
& python -c "import wave,struct; w=wave.open(r'$(Join-Path $work 'silence.wav')','w'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(struct.pack('<'+'h'*48000*2,*([0]*(48000*2)))); w.close()"

function Run-Ff([string[]]$ffargs) { & $ff -hide_banner -loglevel warning -y @ffargs; if ($LASTEXITCODE -ne 0) { throw "ffmpeg failed: $LASTEXITCODE" } }

$sources = @(
  @{ file='C:\Users\aibek\Downloads\Telegram Desktop\part_front_nurda.MOV'; card='01-frontend'; tag='FRONTEND · NURDAULET' },
  @{ file='C:\Users\aibek\Downloads\Telegram Desktop\part_back_aibek.MOV'; card='02-backend-aibek'; tag='BACKEND · AIBEK' },
  @{ file='C:\Users\aibek\Downloads\Telegram Desktop\part_back_adil.MOV'; card='03-backend-adil'; tag='BACKEND · ADIL' },
  @{ file='C:\Users\aibek\Downloads\Telegram Desktop\part_testing.MOV'; card='04-testing'; tag='TESTING' }
)
$parts = @((Join-Path $root 'output\video\Timetable-Intro-20s.mp4'))
$i=0
foreach ($s in $sources) {
  if (!(Test-Path -LiteralPath $s.file)) { throw "Missing source: $($s.file)" }
  $clip = Join-Path $work ("clip-{0}.mp4" -f $i)
  $vf = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x111126,drawbox=x=38:y=38:w=360:h=42:color=0x6D3DF5@0.95:t=fill"
  Run-Ff @('-i',$s.file,'-vf',$vf,'-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-b:a','160k','-ar','48000','-ac','2',$clip)
  $parts += $clip
  $i++
}
$list = Join-Path $work 'concat.txt'
Set-Content -LiteralPath $list -Encoding ascii -Value ($parts | ForEach-Object { "file '$($_ -replace "'", "'\''")'" })
$final = Join-Path $outDir 'Timetable-Defense-Technical-Architecture-and-Testing.mp4'
Run-Ff @('-f','concat','-safe','0','-i',$list,'-c','copy',$final)
Write-Output $final
