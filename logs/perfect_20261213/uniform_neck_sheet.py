from pathlib import Path
from PIL import Image,ImageDraw
root=Path.cwd();out=root/'diagnostics/out/perfect_20261213/uniform_face_transition_credible'
paths=['diagnostics/out/editor_repairs_20261213/perfect_final/uniform_source.png','diagnostics/out/editor_repairs_20261213/uniform_full_context_v51556/uniform.png','diagnostics/out/perfect_20261213/uniform_face_transition_credible/fraction_0.10.png']
canvas=Image.new('RGB',(1536,330),'white');draw=ImageDraw.Draw(canvas)
for i,(path,label) in enumerate(zip(paths,['SOURCE','FULL CONTEXT','FACE TRANSITION 0.10'])):
 pic=Image.open(path).convert('RGB').crop((0,285,512,435)).resize((512,300))
 canvas.paste(pic,(i*512,30));draw.text((i*512+10,8),label,fill='black')
canvas.save(out/'neck_ab.png')
