# Qué cambiar y dónde

[English](../contributor-map.md) · **Español**

Un mapa breve para un primer cambio: dónde vive cada parte de MUN OS y cómo
comprobarla. [Contribuir](../../CONTRIBUTING.es.md) dice cómo se proponen los
cambios; la [arquitectura](../architecture.md) (en inglés), cómo encajan las
partes.

## El mapa

| Para cambiar | Mira en | Compruébalo con |
| --- | --- | --- |
| Lo que dice un panel o un diálogo, sus opciones, los menús | `services/mun-shell/qml/Panels.qml` (textos y opciones), `qml/Main.qml` (navegación, teclas, diálogos), `qml/I18n.qml` (los dos idiomas) | la build de la imagen, que ejecuta las regresiones de comportamiento de la shell; capturas en una consola de laboratorio |
| Un ajuste | `services/mun-shell/src/shellsettings.*` (valores, archivo), `qml/Panels.qml` (su sección), la tabla de ajustes del [README de la shell](../../services/mun-shell/README.md#settings) (en inglés) | los casos de comportamiento `settings` y `home` |
| Lo que dibuja la pantalla principal (la red de luz, los objetos, el arranque) | `services/mun-shell/src/` (`backdrop.*`, `heroicon.*`, `shortintro.*`) | las regresiones de comportamiento; fotogramas y tiempos en una consola de laboratorio |
| La interfaz experimental | `services/mun-shell/qml/stage/` y [su recorrido](#interfaz-experimental) | `make shell-check` en el entorno de la shell, caso `stage` |
| El formato de las tarjetas, `mun-card` | `tools/mun-card/mun_card/`, [formato de tarjeta](../game-cards.md) (en inglés) | `tests/test_card.py` |
| Lectura de tarjetas y paquetes | `services/mun-cardd/` con `cardd.py` (montaje), `card_saves.py` (los archivos de una partida), `card_wire.py` (sus dos sockets), `exfat.py` (detección) y `library.py` (ediciones) | `tests/test_cardd.py`, `tests/test_cardd_library.py`, `tests/test_frame_limits.py` |
| Lanzar un juego y volver | `services/mun-launchd/launchd.py`, con `card_link.py` (sus peticiones al servicio de tarjetas), `display_hold.py` (el modo de la pantalla, del shell al juego), `runtime_profiles.py` (lo que concede un perfil), `session_display.py` y `session_compositor.py` (la pantalla de una sesión), `lifeline.py` (cuándo cayó su compositor), `first_image.py` (su primera imagen), `game_end.py` y `gpu_fault.py` (cómo terminó un juego), `lost_games.py` (el final de un juego que un lanzador reiniciado no puede retomar), `shell_control.py` (la parada y la vuelta del shell), `game_cache.py` (las cachés de los juegos), `preflight.py` (lo que rechaza un lanzamiento antes de que el shell se detenga), `launch_record.py` (las etapas de cada lanzamiento, que se conservan aunque se corte la corriente), `play_time.py` (cuánto se ha jugado a cada juego) y `system_button.py` (el botón que cancela un lanzamiento o cierra un juego), [ejecución](../runtime.md) (en inglés) | `tests/test_launchd.py`, `tests/test_launch_record.py`, `tests/test_play_time.py`, `tests/test_first_image.py`, `tests/test_session_compositor.py`, `tests/test_lifeline.py`, `tests/test_wayland_sessions.py`, `tests/test_game_end.py`, `tests/test_game_cache.py`, `tests/test_preflight.py`, `tests/test_system_button.py`, `tests/test_launchd_loop.py`, `tests/test_lost_games.py`, `tests/test_launch_cleanup.py` |
| El compositor de un juego | `services/mun-compositor/`: `src/` (el módulo de Weston) y `deploy/` (su construcción, su unidad y su usuario), [su README](../../services/mun-compositor/README.md) (en inglés) | `services/mun-compositor/tests/`, que ejecuta su construcción |
| Guardar una partida | `services/mun-launchd/` con `save_gate.py` (conexiones del juego), `directory_saves.py` (la carpeta de partidas de una sesión), `save_units.py` (qué puede ser un archivo guardado) y `launch_frames.py` (límites de los mensajes), [partidas](../saves.md) (en inglés) | `tests/test_save_gate.py`, `tests/test_directory_saves.py`, `tests/test_launchd_input.py` |
| MUN Shape | [MUN Shape](../shape.md) (en inglés), `tools/mun-card/mun_card/shape*.py`, `services/mun-shell/src/shape*`, `examples/shape/` | `tests/test_shape.py`, `tests/test_cardd_shape.py`, los casos de comportamiento `world` y `memory` |
| Restablecer la consola | `services/mun-reset/` | `tests/test_reset.py` |
| Conectarse a una red | `services/mun-network/network.py`, `src/networkcontrol.*` del shell | `tests/test_network.py` |
| Emparejar y conectar mandos | `services/mun-bluetooth/` con `bluetooth.py` (lo que pide Configuración) y `links.py` (la política de enlace en el arranque), `src/bluetoothcontrol.*` y `qml/stage/Pairing.qml` del shell | `tests/test_bluetooth.py`, `tests/test_bluetooth_links.py`, las escenas `stage-pairing` de `services/mun-shell/tests/behaviour.py` |
| Lo que contiene la imagen | `os/mkosi/` (paquetes, archivos, perfiles), `os/inputs.json` (entradas fijadas) | `tests/test_os.py`, `tests/test_deploy.py` y después `./mun dev build` |
| El laboratorio (`./mun dev`, `./mun vm`) | `vm/`, `mun` | `tests/test_vm.py`, `tests/test_mundev.py` |
| Los juegos de ejemplo | `examples/` | sus propias pruebas (`examples/mun-collect/tests`), una tarjeta hecha con `mun-card` |
| La documentación y sus traducciones | `docs/`, `docs/es/`, los `*.es.md` junto a un original, `docs/translations.json` | `make check` |

## Interfaz experimental

Desde la v0.1.0-dev.6, la shell arranca con la interfaz de
`services/mun-shell/qml/stage/`. `MUN_SHELL_DESIGN=orbital` recupera la
interfaz anterior, la de la v0.1.0-dev.5 y anteriores. En
el entorno de compilación de la shell, `make shell-check` ejecuta el caso
`stage` con el binario real y servicios simulados. Para comprobar el
recorrido completo, usa un invitado con los servicios reales.

Para preparar tu primer paquete, sigue [el ejemplo de MUN Collect](../library.md#try-mun-collect)
(en inglés). Si copias el juego a `MUN/` en una microSD exFAT, la partida
se guarda en la consola. Una tarjeta que ocupa todo el medio conserva
su propia partida. Si tienes la misma edición en la biblioteca de la
consola y en la microSD, elige **Extraíble** para probar la copia de la
microSD.

En Juegos, elige la segunda carátula. A abre el mundo del juego y Jugar
inicia una partida. Al salir vuelves a ese mundo. B debe devolver el foco
a la misma carátula. Si se mueve el paisaje al cambiar la zona segura,
revisa `Stage.qml`. Si se pierde el foco, empieza por `GamesScreen.qml`.
Consulta [el diseño de la interfaz](../../services/mun-shell/README.md#the-stage)
(en inglés).

## Las comprobaciones

- **`make check`**, en Linux y en macOS: la documentación (enlaces, anclas,
  traducciones revisadas frente a sus originales), la sintaxis de Python y
  las pruebas del anfitrión en `tests/` ([qué cubre cada una](../../tests/README.md),
  en inglés). No necesita QEMU, ni root, ni red.
- **`./mun dev build`**: construye una imagen en un builder desechable y
  ejecuta las regresiones de comportamiento de la shell sobre el binario
  compilado (la shell necesita Qt, que las comprobaciones del anfitrión no
  tienen).
- **Una consola de laboratorio**: `./mun dev run` arranca una build, `./mun
  vm screenshot` captura lo que hay en pantalla y `./mun dev smoke` juega
  una tarjeta de principio a fin ([laboratorio](../../vm/README.md), en
  inglés).

## Tres tamaños que no hay que confundir

| Qué | Cuánto | Dónde |
| --- | --- | --- |
| El repositorio | unos 38 MiB de archivos, la mitad las escenas de la pantalla frontal y el sonido de arranque (`git ls-files -z \| xargs -0 cat \| wc -c` lo mide); el historial añade más | lo que guarda Git |
| El sistema instalado | 700 MiB en el sistema de archivos raíz de la consola; una descarga de unos 450 MB | lo que produce una build de la imagen |
| Los artefactos locales | unos 450 MB por build, más las imágenes en caché del builder, consolas, tarjetas y fuentes | `.local/`, que Git ignora y desde donde nunca se publica nada |
