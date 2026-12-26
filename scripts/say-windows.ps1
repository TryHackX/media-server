# One sentence of the scripts beside this file, in the language of the wizard that started them, or of Windows.
# ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the system's code page.
function Say {
    param([string] $Polish, [string] $English)
    $Language = if ($env:MEDIA_SERVER_LANGUAGE) { $env:MEDIA_SERVER_LANGUAGE } else { (Get-UICulture).TwoLetterISOLanguageName }
    if ($Language -eq 'pl') { return $Polish }
    return $English
}
