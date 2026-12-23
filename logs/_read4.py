from pathlib import Path
p=Path(r'D:\PROJECTS\AUTOAUTO\roop\img_editor\selected_region_edit.py')
lines=p.read_text(encoding='utf-8',errors='ignore').splitlines()
out=[]
for i in range(5108, min(5160,len(lines))):
    out.append(f"{i+1}: {lines[i]}")
Path('logs/_tmp_rzp2.txt').write_text('\n'.join(out), encoding='utf-8')
print('ok')
