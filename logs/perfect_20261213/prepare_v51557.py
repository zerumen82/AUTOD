from pathlib import Path
root=Path.cwd()
for name in ['run.py','roop/core.py','AGENTS.md','spec/00-PRINCIPIOS.md','README.md']:
 p=root/name;s=p.read_text(encoding='utf-8');s=s.replace('v5.1556','v5.1557');p.write_text(s,encoding='utf-8')
p=root/'diagnostics/probe_ui_http_20261213.py';s=p.read_text(encoding='utf-8');s=s.replace('import json\n','import argparse\nimport json\n',1);s=s.replace('def main():\n    demo = create_ui()', 'def main():\n    parser = argparse.ArgumentParser()\n    parser.add_argument("--report", type=Path, default=Path("logs/fix_all_20261213/ui_http_report.json"))\n    args = parser.parse_args()\n    demo = create_ui()');s=s.replace('Path("logs/fix_all_20261213/ui_http_report.json").write_text(', 'args.report.write_text(');p.write_text(s,encoding='utf-8')
