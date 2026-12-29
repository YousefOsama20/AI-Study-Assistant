# Run on a Windows test PC. Supply the folder containing AIStudyAssistant.exe.
param([string]$AppFolder = $PSScriptRoot)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Net.Http
Add-Type -AssemblyName System.Drawing

function New-ScanFixture {
    # Generate a one-page PDF containing only a raster image.
    $canvas = New-Object Drawing.Bitmap(900,230)
    $graphics = [Drawing.Graphics]::FromImage($canvas)
    $font = New-Object Drawing.Font('Arial',36)
    $jpeg = New-Object IO.MemoryStream
    $pdf = New-Object IO.MemoryStream
    try {
        $graphics.Clear([Drawing.Color]::White)
        $graphics.DrawString('The solar lab is in room 482.', $font, [Drawing.Brushes]::Black, 40, 70)
        $canvas.Save($jpeg, [Drawing.Imaging.ImageFormat]::Jpeg)
        $drawing = "q 450 0 0 115 0 0 cm /Im1 Do Q"
        $objects = @(
            '<< /Type /Catalog /Pages 2 0 R >>',
            '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 450 115] /Resources << /XObject << /Im1 4 0 R >> >> /Contents 5 0 R >>',
            "<< /Type /XObject /Subtype /Image /Width 900 /Height 230 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length $($jpeg.Length) >>",
            "<< /Length $($drawing.Length) >>"
        )
        function Write-PdfAscii([string]$line) {
            $bytes = [Text.Encoding]::ASCII.GetBytes($line + [char]10)
            $pdf.Write($bytes,0,$bytes.Length)
        }
        Write-PdfAscii '%PDF-1.4'
        $offsets = @()
        for ($i=0; $i -lt $objects.Count; $i++) {
            $offsets += $pdf.Position
            Write-PdfAscii "$($i+1) 0 obj"
            Write-PdfAscii $objects[$i]
            if ($i -eq 3) {
                Write-PdfAscii 'stream'
                $jpeg.WriteTo($pdf)
                $pdf.WriteByte(10)
                Write-PdfAscii 'endstream'
            }
            if ($i -eq 4) {
                Write-PdfAscii 'stream'
                Write-PdfAscii $drawing
                Write-PdfAscii 'endstream'
            }
            Write-PdfAscii 'endobj'
        }
        $xref = $pdf.Position
        Write-PdfAscii 'xref'
        Write-PdfAscii '0 6'
        Write-PdfAscii '0000000000 65535 f '
        foreach ($pos in $offsets) { Write-PdfAscii ('{0:D10} 00000 n ' -f $pos) }
        Write-PdfAscii 'trailer'
        Write-PdfAscii '<< /Size 6 /Root 1 0 R >>'
        Write-PdfAscii 'startxref'
        Write-PdfAscii "$xref"
        Write-PdfAscii '%%EOF'
        return ,$pdf.ToArray()
    } finally {
        $font.Dispose()
        $graphics.Dispose()
        $canvas.Dispose()
        $jpeg.Dispose()
        $pdf.Dispose()
    }
}

$exe = Join-Path (Resolve-Path -LiteralPath $AppFolder) 'backend\AIStudyBackend.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'Supply the extracted or installed application directory.' }
$library = Join-Path ([IO.Path]::GetTempPath()) ('StudyCheck-' + [guid]::NewGuid().ToString('N'))
$info = New-Object Diagnostics.ProcessStartInfo
$info.FileName = $exe
$info.WorkingDirectory = (Split-Path -Parent $exe)
$info.CreateNoWindow = $true
$info.UseShellExecute = $false
$info.RedirectStandardOutput = $true
$info.RedirectStandardInput = $true
$info.EnvironmentVariables['AISTUDY_DATA_DIR'] = $library
$info.EnvironmentVariables['PATH'] = "$env:WINDIR\System32;$env:WINDIR"
foreach ($key in @('OPENAI_API_KEY','COHERE_API_KEY','GEMINI_API_KEY','TESSERACT_CMD','TESSDATA_PREFIX','PYTHONHOME','PYTHONPATH')) {
    $info.EnvironmentVariables.Remove($key)
}
$child = [Diagnostics.Process]::Start($info)
$handler = New-Object Net.Http.HttpClientHandler
$handler.UseProxy = $false
$handler.AllowAutoRedirect = $false
$http = New-Object Net.Http.HttpClient($handler)
try {
    $line = $child.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(90000) -or -not $line.Result) { throw "Startup failed. Check $library\logs" }
    $hello = $line.Result | ConvertFrom-Json
    $http.BaseAddress = [uri]("http://127.0.0.1:" + [int]$hello.port + "/api/v1/")
    $http.DefaultRequestHeaders.Authorization = New-Object Net.Http.Headers.AuthenticationHeaderValue('Bearer',$hello.token)
    $ready = $http.GetStringAsync('ready').Result | ConvertFrom-Json
    if (-not $ready.ocr -or $ready.embeddings -or $ready.generation) { throw 'Check offline OCR settings.' }
    $form = New-Object Net.Http.MultipartFormDataContent
    $part = New-Object Net.Http.ByteArrayContent(,(New-ScanFixture))
    $part.Headers.ContentType = New-Object Net.Http.Headers.MediaTypeHeaderValue('application/pdf')
    $form.Add($part, 'file', 'check.pdf')
    $response = $http.PostAsync('data/upload/1?auto_process=true', $form).Result
    $null = $response.EnsureSuccessStatusCode()
    $job = $response.Content.ReadAsStringAsync().Result | ConvertFrom-Json
    for ($i=0; $i -lt 360; $i++) {
        Start-Sleep -Milliseconds 250
        $state = $http.GetStringAsync('data/jobs/1/' + $job.job_id).Result | ConvertFrom-Json
        if ($state.status -notin @('queued','processing','indexing')) { break }
    }
    if ($state.status -ne 'awaiting_index' -or $state.saved_images -ne 1) { throw "OCR failed. Check $library\logs" }
    $query = New-Object Net.Http.StringContent('{"text":"482"}',[Text.Encoding]::UTF8,'application/json')
    $response = $http.PostAsync('projects/1/search', $query).Result
    $null = $response.EnsureSuccessStatusCode()
    $hits = $response.Content.ReadAsStringAsync().Result | ConvertFrom-Json
    if ($hits.results[0].page_number -ne 1) { throw 'OCR search failed.' }
    Write-Output "PASS - Windows $([Environment]::OSVersion.Version), offline startup, PDF upload, image OCR and search."
} finally {
    $http.Dispose()
    $child.StandardInput.Close()
    if (-not $child.WaitForExit(75000)) { $child.Kill(); $child.WaitForExit() }
    $child.Dispose()
    if ((Test-Path -LiteralPath $library) -and
        (Split-Path -Parent (Resolve-Path -LiteralPath $library).Path) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
        (Split-Path -Leaf $library) -match '^StudyCheck-[0-9a-f]{32}$' -and $hits -and $hits.results.Count) {
        Remove-Item -LiteralPath $library -Recurse -Force
    }
}
