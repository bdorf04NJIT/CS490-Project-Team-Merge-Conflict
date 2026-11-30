$downloads = "$env:USERPROFILE\Downloads"
$transcript = "$downloads\S3-016-transcript.md"

Get-Clipboard -Raw | Set-Content -LiteralPath $transcript -Encoding UTF8

Get-Item $transcript | Select-Object FullName, Length
