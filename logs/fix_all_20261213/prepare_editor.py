import pathlib
root=pathlib.Path(__file__).resolve().parents[2]
p=root/'roop/img_editor/img_editor_manager.py'; s=p.read_text(encoding='utf-8-sig')
def change(old,new):
 global s
 if old not in s: raise RuntimeError('Missing anchor: '+old[:90])
 s=s.replace(old,new,1)
change("""                changes if changes else [raw_prompt, translated_prompt],
""","""                [raw_prompt, translated_prompt],
                queries=self._request_change_queries([raw_prompt, translated_prompt]),
""")
change("""            changes = [
                change for change in (
                    self._imperative_change(raw_prompt),
                    self._imperative_change(translated_prompt),
                ) if change
            ]
""",'')
change("""                        extended = self._complete_request_surface(
                            img, surface, whole, source_faces,
                            masker=self._get_clipseg_masker(),
                            complete_hair=False,
                        )
                        if extended is not None:
                            surface = extended
""","""                        # The semantic surface was already completed/refined.
                        # Repeating the colour flood over the whole photo grew
                        # 3.7% measured hair to 32.5% of the photograph.
""")
change('                    whole = Image.new("L", img.size, 255)\n                    for item in subject_passes:\n','                    for item in subject_passes:\n')
change('                        if coverage < 0.08:\n','                        from roop.img_editor.element_selection import load_settings\n                        if coverage < load_settings()["segmenter"]["min_coverage"]:\n')
helper="""    @staticmethod
    def _measured_sampling(operation: str) -> dict:
        from roop.img_editor.element_selection import load_settings

        sample = dict(load_settings()["edit"]["measured_sampling"][operation])
        if (int(sample["num_inference_steps"]) < 1
                or not 0.0 < float(sample["denoise"]) <= 1.0
                or not isinstance(sample["no_kontext"], bool)):
            raise ValueError(f"Invalid measured sampling recipe: {operation}")
        return sample

"""
change('    def _compose_background_prompt(self, instruction: str) -> str:\n',helper+'    def _compose_background_prompt(self, instruction: str) -> str:\n')
change("""                            appearance_sample = {
                                "num_inference_steps": 12, "denoise": 1.0,
                                "no_kontext": True,
                            }
""",'                            appearance_sample = self._measured_sampling("background")\n')
change("""                        if passes_used >= max_passes:
                            # v5.1517: presupuesto agotado en rutas previas —
""","""                        if region_edit and authority_facts.get("structural_remove"):
                            appearance_sample = self._measured_sampling("removal")
                        elif recolor_edit or (body_edit and body_request_region is not None):
                            appearance_sample = self._measured_sampling("surface")
                            sampling_mask = None
                            print("[ImgEditor] Superficie medida: edición nativa del original; el pegado conserva su región", flush=True)
                        if passes_used >= max_passes:
                            # v5.1517: presupuesto agotado en rutas previas —
""")
change("""                                if is_available():
                                    print(
""","""                                from roop.img_editor.element_selection import load_settings
                                fill_mode = load_settings()["edit"]["removal_fill_mode"]
                                if fill_mode not in ("lama", "selected_engine"):
                                    raise ValueError("Invalid edit.removal_fill_mode")
                                if fill_mode == "lama" and is_available():
                                    print(
""")
change("""        result = source.copy()
        tile = int(settings["recolor_texture_tile_px"])
""","""        result = source.copy()
        full_src = cv2.cvtColor(np.asarray(view), cv2.COLOR_RGB2LAB).astype(np.float32)
        full_edit = cv2.cvtColor(np.asarray(edited.resize(view.size, Image.Resampling.LANCZOS)), cv2.COLOR_RGB2LAB).astype(np.float32)
        inside = np.asarray(measured) >= 128
        light_delta = float(np.median((full_edit[..., 0] - full_src[..., 0])[inside]))
        adjust_light = abs(light_delta) >= float(settings["recolor_texture_min_luminance_shift"])
        luminance = None
        if adjust_light:
            sigma = max(1.0, span / scale * float(settings["recolor_texture_luminance_sigma_fraction"]))
            # Keep source detail and transfer the generated low-frequency light.
            luminance = np.clip(full_src[..., 0]
                + cv2.GaussianBlur(full_edit[..., 0], (0, 0), sigma)
                - cv2.GaussianBlur(full_src[..., 0], (0, 0), sigma), 0, 255)
        tile = int(settings["recolor_texture_tile_px"])
""")
change("""                src_lab[..., 1:] = edit_lab[..., 1:]
                coloured = cv2.cvtColor(src_lab, cv2.COLOR_LAB2RGB)
""","""                src_lab[..., 1:] = edit_lab[..., 1:]
                if luminance is not None:
                    src_lab[..., 0] = luminance[y:y2, x:x2].astype(np.uint8)
                coloured = cv2.cvtColor(src_lab, cv2.COLOR_LAB2RGB)
""")
change("""        local_allowed = Image.fromarray(allowed, "L").crop(box)
        changed = self._changed_zone_on_subject(
""","""        geometry_measured = False
        if request_region is None:
            from roop.img_editor.element_selection import load_settings
            minimum = float(load_settings()["edit"]["body_geometry_min_seed_overlap"])
            masker = self._get_clipseg_masker()
            if masker is not None:
                base = allowed >= 96
                for text in texts:
                    for query in self._visual_subject_descriptions(text):
                        for photo in (source, updated_photo):
                            measured = masker.generate_mask(photo, query)
                            if measured is None:
                                continue
                            candidate = np.asarray(measured.convert("L").resize(source.size, Image.Resampling.NEAREST)) >= 96
                            count, labels = cv2.connectedComponents(candidate.astype(np.uint8))
                            for label in range(1, count):
                                component = labels == label
                                if (component & base).sum() / max(1, int(component.sum())) >= minimum:
                                    allowed[component] = 255
                                    geometry_measured = True
        local_allowed = Image.fromarray(allowed, "L").crop(box)
        changed = self._changed_zone_on_subject(
""")
change("""        if request_region is not None:
            # Región pedida medida → se pega entera""","""        if request_region is not None or geometry_measured:
            # Región pedida medida → se pega entera""")
(root/'logs/fix_all_20261213/manager_candidate.py').write_text(s,encoding='utf-8')
print('MANAGER_CANDIDATE_PREPARED')
