Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = base
pyw = base & "\venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then
  MsgBox "No se encuentra venv\Scripts\pythonw.exe", 16, "AutoAuto"
  WScript.Quit 1
End If
shell.Run """" & pyw & """ run.py", 0, False
