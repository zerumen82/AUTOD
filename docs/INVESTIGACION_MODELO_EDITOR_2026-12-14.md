# Evaluación del motor de edición — estado v5.1568 (2026-12-14)

> Actualización v5.1569: [contratos Qwen reparados](REPARACION_CLIENTE_QWEN_2026-12-14.md).
> El tope universal de ocho pasos ya se eliminó; los problemas técnicos y las
> recetas descritos debajo pertenecen a la comparación histórica v5.1568.
> Auto sigue LongCat y no hay cierre visual general.

La investigación inicial se ha contrastado con código, modelos en disco,
fuentes oficiales y salidas reales. El [informe global](REVISION_GLOBAL_Y_MOTOR_2026-12-14.md)
contiene defectos reproducidos, continuidad de las otras funciones y evidencia.

## Estado instalado

- RTX 3060 Ti de 8 GB. ComfyUI **0.48.2**, Torch **2.8.0+cu128**.
- Qwen-Image-Edit-2511 Q2_K y encoder Qwen2.5-VL fp8 ya instalados y probados.
- Qwen Image 2.1 Turbo Q4_K_M (~3,91 GiB), encoder Qwen3-VL W4A8 (~6,31 GiB)
  y VAE propio (~0,68 GiB) ya instalados y probados. Son tamaños en disco,
  no una suma de VRAM residente; hay offload. La instalación ya se autorizó
  antes de esta revisión; no se descargan modelos nuevos aquí.
- Auto conserva LongCat para ruta general/apariencia. `edit.qwen_version=nsfw`;
  `qwen21` es una variante candidata, todavía no el default.

## Qué demuestran las muestras existentes

| Motor / receta | Evidencia y límite |
| --- | --- |
| LongCat Turbo, 8 pasos | Tacones eliminados en dos fotos con integración local mejorada; anatomía/anillo de tobillo siguen abiertos. Pasar a 20 pasos empeoró ese caso. No demuestra un techo universal del modelo. |
| Qwen2511 Q2_K, receta del cliente actual | 253,81 s totales/127,9 s motor: añade tacones negros y deteriora el suelo. Es un fallo visual real de esa receta. |
| Qwen2.1 Turbo Q4_K_M, 8 pasos/CFG1 | 159,09 s totales/57,8 s motor: pies visualmente más naturales en esa foto. `compliant=False` y diferencias fuera de la zona local; no es cierre de categoría. |

Las dos pruebas Qwen usan la misma foto, instrucción y semilla. No son un A/B
que aísle únicamente el modelo: encoder, grafo y receta son diferentes.
Las muestras adicionales reales de pelo, material y eliminación se registran
en `logs/revision_global_v51568_20261214/qwen21_additional_real/` y se valoran
en el informe global: pelo negro convincente (198,08 s primera carga), traje
azul con terciopelo no demostrado (53,05 s) y casco eliminado con reconstrucción
(52,39 s). Su alcance es el cliente directo, sin integración local: misma foto
y semilla, sin PASS visual del usuario.

## Correcciones a la interpretación anterior

1. Comfy0.19 y «Qwen2.1 no está en disco» quedaron superados por v5.1568.
2. No se puede atribuir causalmente el fallo 2511 a Q2 o a los 8 GB: el cliente
   reduce cualquier solicitud a ocho pasos, usa `TextEncodeQwenImageEdit` y
   no prueba el pipeline Plus. La [ficha oficial de 2511](https://huggingface.co/Qwen/Qwen-Image-Edit-2511)
   ilustra `QwenImageEditPlusPipeline` con 40 pasos.
3. La [presentación oficial de Qwen2.1](https://github.com/QwenLM/Qwen-Image-2.1)
   describe generación y edición unificadas y un componente visual de 7B.
   Eso no acredita por sí mismo naturalidad, velocidad local ni ausencia de
   rechazos en todas las peticiones del usuario.
4. Las cifras de rechazos de encoders alternativos citadas inicialmente no
   fueron medidas aquí; se retiran como criterio de aceptación. Tampoco una
   etiqueta NSFW demuestra el requisito de versatilidad «sin censura».
5. El arreglo `_vision_body=False` de v5.1567 evita perder entregas alternativas;
   no corrige anatomía ni cumplimiento de instrucciones.

## Opinión y continuación

Continuar la evaluación del 2.1 ya instalado es razonable por su mejora visible
en el caso de pies. Antes de promoverlo: reparar tamaños/cancelación/upload y
timeouts, sacar su receta a configuración, validar exterior e integración local,
ampliar fotos/semillas a las nueve categorías y comprobar las otras funciones
con el backend nuevo. No recomiendo otra descarga basada en el fallo 2511
actual. No se declara cambio de motor completado ni PASS visual del usuario.
