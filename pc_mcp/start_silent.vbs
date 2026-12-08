Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = "D:\python3.11\pythonw.exe"
If Not fso.FileExists(pyw) Then
    pyw = "pythonw.exe"
End If

cmd = """" & pyw & """ """ & baseDir & "\server.py"""
shell.CurrentDirectory = baseDir
shell.Run cmd, 0, False
