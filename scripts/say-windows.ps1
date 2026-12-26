# One sentence of the scripts beside this file, in the language of the wizard that started them; Polish by hand.
# ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the system's code page.
function Say {
    param([string] $Polish, [string] $English)
    if ($env:MEDIA_SERVER_LANGUAGE -eq 'en') { return $English }
    return $Polish
}
