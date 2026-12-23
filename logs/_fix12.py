from pathlib import Path
p=Path(r'D:\PROJECTS\AUTOAUTO\roop\img_editor\selected_region_edit.py')
t=p.read_text(encoding='utf-8')
old = """                if nt:
                    notes.append(_note_text)
                if out is not None:
                    current = out
                    succeeded += 1
                    if _note_reports_residual_failure(nt):
                        failed.append(comp)
                else:
                    failed.append(comp)
                    if target_query and not _no_generation:
                        notes.append(
                            f"el componente {idx + 1}/{len(zones)} no produjo "
                            f"imagen: {TARGET_RESIDUAL_FAIL}")"""
new = """                if nt:
                    notes.append(_note_text)
                if out is not None:
                    _accept_comp = True
                    if target_query and not _no_generation:
                        try:
                            _before_px = _measured_residual(manager, current, verify_comp, target_query)
                            _after_px = _measured_residual(manager, out, verify_comp, target_query)
                        except Exception:
                            _before_px = _after_px = None
                        if (_before_px is not None and _after_px is not None
                                and int(_after_px) > int(_before_px)):
                            _accept_comp = False
                            print(
                                f"[ImgEditor] Componente {idx + 1}/{len(zones)}: "
                                f"reintento peor ({_after_px} px > {_before_px} px); "
                                "se conserva el resultado anterior",
                                flush=True,
                            )
                            notes.append(
                                f"componente {idx + 1}/{len(zones)} empeoró "
                                f"({_after_px}>{_before_px} px); se conserva anterior")
                            failed.append(comp)
                    if _accept_comp:
                        current = out
                        succeeded += 1
                        if _note_reports_residual_failure(nt):
                            failed.append(comp)
                else:
                    failed.append(comp)
                    if target_query and not _no_generation:
                        notes.append(
                            f"el componente {idx + 1}/{len(zones)} no produjo "
                            f"imagen: {TARGET_RESIDUAL_FAIL}")"""
if old not in t:
    print('NOT FOUND')
    raise SystemExit(1)
p.write_text(t.replace(old, new, 1), encoding='utf-8')
print('ok')
