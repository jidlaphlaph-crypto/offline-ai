Set WshShell = CreateObject("WScript.Shell")

' 1. Start Ollama server silently in the background (if not already running)
WshShell.Run "powershell -WindowStyle Hidden -Command ""if (-not (Get-Process ollama -ErrorAction SilentlyContinue)) { Start-Process ollama -ArgumentList 'serve' -WindowStyle Hidden }""", 0, False

' 2. Start Streamlit silently in the background
WshShell.Run "powershell -WindowStyle Hidden -Command ""streamlit run C:\ai\app.py --server.headless true --server.port 8501""", 0, False

' 3. Wait 4 seconds for both engines to initialize, then open the app window
WScript.Sleep 4000
On Error Resume Next
WshShell.Run "chrome.exe --app=http://localhost:8501", 1, False
If Err.Number <> 0 Then
    WshShell.Run "msedge.exe --app=http://localhost:8501", 1, False
End If
