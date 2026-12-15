# Image Editor — continuación v5.1557 (2026-12-13)

## Decisiones vigentes

El usuario permite ajustar fondo y encuadre en cambios fuertes de cuerpo
completo medido, para evitar cortes de pegado. El permiso no se extiende a
ropa, pelo, partes locales ni otras personas. Autoriza investigar la distinción
automática de color/material con Qwen local y rechaza controles nuevos.
La interfaz permanece igual. No hay un clasificador nuevo activado en producción.

## Cuerpo: cambio incorporado y evidencia

La política `edit.body_frame_policy` conserva el fotograma generado completo
cuando la petición corporal fuerte mide una sola persona completa. Rechaza
regiones locales, cambios de postura y otras operaciones incompatibles. Comprueba
caras antes de entregar; ignora detecciones menores que el mínimo facial ya
configurado. Esto no demuestra ausencia de personas pequeñas en toda imagen.

El texto configurable solicita mantener ropa, accesorios, objetos y luz, con
el ajuste de encuadre necesario. El render real final se ejecutó sin parches:

- [Salida corporal](../diagnostics/out/editor_repairs_20261213/body_frame_production_final_v51556/body.png).
- [Log de ejecución](../logs/perfect_20261213/body_production_final_v51556.txt):
  110,06 s totales, 65 s declarados por la edición y 250.178 píxeles cambiados.
- Salida idéntica al candidato inspeccionado: guantes visibles, desaparecen los
  cortes diagonales de bandera/fondo y el recorte rectangular del casco.

No se acredita altura exacta, parecido general ni aceptación visual del usuario.
Los ensayos que perdían guantes y el denoise reducido se rechazaron; no describen
la receta actual.

## Color automático: experimentos rechazados y límite actual

Qwen2.5 3B Q4_K_M instalado se evaluó en CPU con cuatro hilos. Los protocolos
binario y de extracción siguen confundiendo material/forma con solo color.
Combinar ambos sobre 64 instrucciones nuevas obtuvo 55/64, cuatro falsos de
color y tres aceptaciones incorrectas para la paleta de un solo color
(cachemira rosa, gasa lavanda y plata ambigua). Mediana 5,047 s y máximo 7,578 s
por instrucción, con modelo cargado. [Resultados reales](../logs/perfect_20261213/qwen_surface_policy/consensus_holdout/report.json).

La comprobación adicional de cobertura gramatical y conceptos locales elimina
los falsos observados en el conjunto de 160 casos, pero acepta solo cinco.
No basta para presentar una solución general; no se incorpora al editor.
[Auditoría sobre resultados guardados](../logs/perfect_20261213/qwen_surface_policy/guard_audit_v2.json).

La transferencia espacial de crominancia se rechazó porque copiaba contornos
desplazados dentro del traje. La paleta estadística conserva mejor la geometría
en dos fotos y mantiene caras/exterior sin cambios, pero es una recomposición
de brutos guardados, no un render integral ni una solución validada en variedad.
[Comparativa etiquetada](../diagnostics/out/perfect_20261213/comparativa_v51557.png).
Las rutas de material/forma mantienen su procesamiento vigente.

El usuario ha autorizado descargar y probar Qwen2.5 7B Q4_K_M oficial:
4.683.073.632 bytes, revisión y SHA256 fijados, inferencia CPU local y mismo
runtime instalado. Descarga autorizada en curso; antes de
incorporarlo se medirán errores, RAM, compatibilidad y tiempo con protocolos
congelados. [Plan concreto](../logs/perfect_20261213/qwen_surface_policy/model7b_plan.json).
No se presupone que un modelo mayor resuelva los errores.

## Verificación técnica y pendientes

- Política corporal 15/15; barrido pertinente 19/19. Reviewer independiente:
  APPROVE técnico acotado al cambio corporal; color experimental excluido.
- Ruff de producción y build v5.1557 verdes. [Build](../logs/perfect_20261213/build_v51557.txt).
- UI HTTP real final limpia: v5.1557, 189 dependencias, 175 endpoints, 13 motores
  Generate y firmas Android 10/9/8. [Informe](../logs/perfect_20261213/ui_http_v51557_final.json).
  Esto no verifica interacción gráfica completa ni un APK nuevo.
- Ninguna categoría cerrada: falta PASS visual del usuario, diversidad de fotos,
  solución automática de color y los lotes FaceSwap representativos anteriores.

Continuación documental y cuatro diagnósticos: Ruff/diff-check y reviewer
independiente APPROVE acotado; recontados casos/hashes y ausencia de referencias
productivas a los gates experimentales. [Auditoría](../logs/perfect_20261213/continuation_audit_v51557.json).

No se actualizan paquetes ni se crea commit. El modelo autorizado permanece
fuera del procesamiento de producción hasta medir los resultados.
La bitácora vigente es [MEMORY](../MEMORY.md).
