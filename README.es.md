# MUN OS

[English](README.md) · **Español**

MUN OS es el sistema operativo abierto de MUN, una consola de videojuegos
independiente en desarrollo: se conecta a tu tele y tus juegos se quedan en
ella para jugar sin conexión. Ya puedes probarlo en tu ordenador, como una
consola virtual.

> **Estas páginas describen la v0.1.0-dev.6.1**, una versión preliminar de
> desarrollo: una imagen ARM64 experimental para una consola virtual, no la
> consola en sí. Hasta que esté en la
> [página de versiones](https://github.com/Play-MUN/mun-os/releases), usa
> [la v0.1.0-dev.6 con sus propias instrucciones](https://github.com/Play-MUN/mun-os/blob/v0.1.0-dev.6/docs/es/getting-started.md).
> [Lo que funciona y lo que todavía no](#lo-que-funciona-hoy-y-lo-que-todavía-no).

![MUN OS v0.1.0-dev.6.1 en la consola virtual: Reef, el ejemplo del movimiento de MUN Shape, un mar de coral en movimiento con su portal abierto, la hora arriba y Jugar abajo](docs/images/opening.es.jpg)

- **[Prueba MUN OS](docs/es/getting-started.md).** Descarga la versión
  preliminar y arranca la consola virtual, sin compilar: necesitas Python y
  QEMU ([compatibilidad](docs/es/compatibility.md)). **No trae juegos:** solo
  los ejemplos propios de MUN OS, como Reef, el de la imagen de
  arriba, y MUN Collect, un pequeño juego de prueba.
- **[Haz un juego para MUN](docs/es/guides/create-game-card.md).** Empaqueta
  tu juego, [trae uno que ya exista](docs/es/guides/port-a-game.md) y
  [viste la consola con él](docs/es/guides/shape-your-game.md) con MUN Shape.
- **[Contribuir](CONTRIBUTING.es.md#cómo-ayudar).** Pruébalo en tu
  ordenador, cuéntanos lo que falla, traduce o toma una de las
  [tareas que necesitamos hoy](CONTRIBUTING.es.md#primeras-tareas).

## Tuyo, y sin conexión

MUN empieza en digital: una consola que juega sin conexión, que se puede
reparar y que además es un kit de desarrollo.

- **Tus juegos se quedan en tu consola.** Un juego de su biblioteca arranca
  sin cuenta, sin activación y sin red, y lo sigue haciendo.
- **Tu progreso se queda con él.** Las partidas de un juego se guardan en la
  consola.
- **Solo se conecta si tú quieres.** La consola arranca sin conexión;
  internet lo decide el jugador, en Configuración.
- **El formato físico es hacia donde va MUN:** la idea de la que nació, en
  estudio, sin fecha. Las tarjetas hechas para versiones anteriores se
  siguen jugando, con sus partidas en la tarjeta.

## Lo que funciona hoy, y lo que todavía no

MUN OS v0.1.0-dev.6.1 es una versión preliminar de desarrollo
([qué ha cambiado desde la v0.1.0-dev.6](docs/after-dev6.md), en inglés). En
la consola virtual:

- **Inicio** aparece tras una breve introducción con el último juego al que
  se jugó: dónde está, cuándo se jugó por última vez y cuánto tiempo en
  total, su propio mundo o su portada detrás, y *Jugar* o *Continuar*. Un
  arco de navegación lleva a Juegos, Universo, Inicio, Configuración, Apagar
  y Reiniciar. En Configuración
  puedes ajustar la pantalla, el sonido, la red, los mandos, el idioma
  (español o inglés), la hora, la apariencia y las opciones del sistema. Las
  secciones *Almacenamiento* y *Privacidad* aparecen en la lista y dicen
  *No disponible todavía*.
- **Juegos** muestra la biblioteca: juegos guardados como archivos en la
  consola, o en una carpeta llamada `MUN` de una microSD normal
  ([biblioteca](docs/library.md), en inglés; experimental). La interfaz
  todavía no puede copiar un juego a la consola. Al elegir uno se abre su **prepantalla**: el juego tiene la pantalla, con su propia fila de
  opciones (Jugar y las que declare, como Logros o Galería), y B vuelve.
- **Teclado y mandos.** El teclado maneja la consola virtual, que no tiene
  Bluetooth. En [MUN Dev](docs/es/mun-dev.md) un mando maneja todos los menús
  y los juegos lo leen; Configuración empareja y olvida mandos Bluetooth, y
  la barra de arriba los muestra con su batería.
- **Los juegos se ejecutan aislados**, se validan antes de que se ejecute
  nada suyo y devuelven la consola terminen como terminen; el botón del
  sistema de la consola termina un juego en cualquier momento. Los juegos
  hechos con SDL u OpenGL arrancan en la resolución de la consola. En beta, un
  juego puede dibujar con [Vulkan 1.3](docs/runtime.md#runtime-profiles) (en
  inglés) en una ventana propia, y puede encontrar la próxima vez lo que
  compiló, si la consola tiene sitio para ello.
- **MUN Shape v1:** un paquete declarativo de recursos que trae un juego (una
  paleta, un mundo detrás de su prepantalla, transiciones y sonidos) y que la
  consola dibuja con su propio código; nada de él se ejecuta. MUN conserva la
  disposición, los textos, Configuración y la legibilidad, y el jugador
  decide cuánto mostrar.
- **El movimiento de MUN Shape, un borrador experimental:** una escena que se
  mueve detrás de la prepantalla y le responde, declarada como datos y
  reproducida por el propio reproductor de la consola. **Reef** es su
  ejemplo. Los nombres y límites del borrador pueden cambiar en cualquier
  versión ([movimiento de MUN Shape](docs/shape-motion.md), en inglés).
- **Ejemplos:** MUN Collect, un juego pequeño; una prueba de gráficos y
  sonido; paquetes de MUN Shape (`sea`, `paper` y Reef, con el estudio que lo
  hace).

| Inicio | Configuración |
| --- | --- |
| ![Inicio en la consola virtual: Reef, el último juego al que se jugó, con Jugar, su mar de coral en movimiento detrás, y el arco abajo con Juegos, Universo, Inicio, Configuración y Apagar](docs/images/home.es.jpg) | ![Configuración en la consola virtual, en Pantalla: las secciones a la izquierda y los ajustes de la pantalla a la derecha](docs/images/settings.es.jpg) |

Son capturas de la consola virtual
([de dónde sale cada imagen](docs/images/README.md), en inglés); la de
arriba es la prepantalla de Reef, el ejemplo del movimiento de MUN Shape.

**MUN Dev** es el perfil experimental para la Radxa Dragon Q6A. Admite
1080p a 60 Hz por HDMI, sonido, mandos Bluetooth, una biblioteca en
microSD y juegos dibujados por su GPU con Vulkan. La imagen la construyes tú.
La [guía de MUN Dev](docs/es/mun-dev.md) recoge las pruebas en la placa y sus
resultados.

La imagen incluye el servicio de **[3MB1](docs/front-display.md)**
(en inglés), la pantalla frontal opcional, y las escenas propias de la
consola para ella, en el idioma de la consola (inglés o español): un
momento de espera mientras la consola arranca, el logo de MUN y una
bienvenida cuando Inicio está listo, una escena de carga mientras arranca
un juego y una despedida cuando termina, un adiós cuando la consola se
apaga y un barrido del panel cada 30 minutos mientras no se muestra nada. Los juegos dibujan lo
suyo con su API. El servicio solo arranca si está presente el dispositivo
SPI; la imagen de la Q6A activa SPI 12 para él. La consola virtual
funciona sin el panel.

**Siguen en desarrollo** las actualizaciones de juegos y del sistema, la
consola montada y Universo, que enseña lo que tendrá: una tienda, un catálogo,
un lugar para crear y una comunidad. Consulta los planes
en [Arquitectura](docs/architecture.md) (en inglés).

## Abierto, y hacia dónde va

La obra propia de MUN OS está bajo la [Apache License 2.0](LICENSE): puedes
estudiar el código, cambiarlo, reconstruir la imagen y distribuirla en los
términos de sus licencias. Cada versión publica el código fuente
correspondiente de cada paquete de su imagen; los componentes de terceros
conservan sus propios términos, y los nombres y logotipos de MUN y Play MUN,
el arranque de MUN, los sonidos de la interfaz y las escenas de la pantalla
frontal no están bajo esa licencia: tienen
[sus propios términos](NAME-AND-LOGO.txt) ([licencias](docs/licensing.md),
en inglés).

Hoy una versión preliminar trae una imagen experimental, ARM64 como la
consola, que QEMU ejecuta como consola virtual; la propia imagen lo dice
(`environment = "qemu-arm64"`, `release = false`). El código fuente también
tiene el perfil de MUN Dev para la Radxa Dragon Q6A, la placa sobre la que se
hace MUN: la consola tiene **una configuración de hardware con soporte
oficial**, y la consola montada y las construcciones caseras sobre ella
usarán la misma imagen oficial. Abierto y adaptable no significa que
funcione hoy en cualquier placa: un port físico necesita su propia
integración (arranque, pantalla, sonido, entrada, almacenamiento), como
muestra el perfil de MUN Dev, y los ports a otro hardware son bienvenidos
como forks mantenidos de forma independiente. Las
[versiones](https://github.com/Play-MUN/mun-os/releases), las
[pull requests](https://github.com/Play-MUN/mun-os/pulls) y
[playmun.com](https://playmun.com) muestran hacia dónde va.

## Dónde funciona

Todos los ordenadores de abajo ejecutan la misma imagen con las mismas
herramientas; solo cambia cómo se instala QEMU
([primeros pasos](docs/es/getting-started.md#1-qué-necesitas)). QEMU ejecuta
la consola con la virtualización del propio procesador en un ordenador ARM64
cuyo sistema se la ofrece a QEMU (macOS en Apple Silicon, Linux con KVM); si
no, en x86_64 y en ARM64 por igual, emula el procesador: la misma consola,
más lenta.

| Tu ordenador | El procesador de la consola | Comprobado |
| --- | --- | --- |
| macOS, Apple Silicon | Virtualizado (HVF) | v0.1.0-dev.6 en un Mac (macOS 27) y en CI en macOS 15, sin ventana y emulado |
| Linux, x86_64 o ARM64 | Emulado; KVM en ARM64 todavía sin probar | v0.1.0-dev.6 en CI, sin ventana |
| Windows, x86_64 o ARM64 | Emulado | v0.1.0-dev.6 en CI (Windows Server 2025; Windows 11 ARM64), sin ventana |

«En CI» es el flujo Hosts: descargar una versión preliminar, arrancar la
consola, jugar su juego y apagar, en las máquinas virtuales de GitHub, sin
ventana. Comprueba los propios archivos de cada versión antes de publicarlos,
y las notas de esa versión dan el resultado.

Fuera de QEMU, MUN OS funciona en MUN Dev, con un perfil propio:
[lo que se ha comprobado allí](docs/es/mun-dev.md#qué-se-ha-comprobado).

## Principios

- Un juego que tienes arranca sin conexión, sin cuenta ni servidor de
  activación, y lo sigue haciendo. Las funciones en línea opcionales deben
  ser explícitas, e internet lo decide el jugador.
- La consola se puede abrir y reparar, y además es un kit de desarrollo.
- El almacenamiento de la consola guarda el sistema, la biblioteca del
  jugador y sus partidas, la recuperación, y cachés y espacio temporal
  acotados.
- Las actualizaciones, cuando existan, mantienen disponible la versión
  original de un juego.
- El software común depende de contratos de MUN y de Linux; los detalles de
  arranque, GPU, NPU, pantalla frontal y temperatura pertenecen a la
  integración del hardware.
- Los datos de juego que aporta un jugador están separados del software de
  MUN: MUN OS no trae más juegos que sus propios ejemplos.

## Documentación

- [Primeros pasos](docs/es/getting-started.md) y
  [compatibilidad](docs/es/compatibility.md)
- [Construir la imagen tú mismo](docs/es/getting-started.md#construir-la-imagen-tú-mismo)
  desde entradas fijadas, cambiarla y ejecutar la tuya (comprobado en un Mac
  con Apple Silicon)
- [Haz un juego para MUN](docs/es/guides/create-game-card.md) y
  [trae un juego a MUN](docs/es/guides/port-a-game.md)
- [Viste la consola con tu juego](docs/es/guides/shape-your-game.md) con MUN
  Shape, y [míralo en acción](docs/es/guides/see-shape-in-action.md)
- Para quien hace juegos: [la imagen del juego](docs/game-cards.md),
  [la biblioteca](docs/library.md), [partidas](docs/saves.md),
  [ejecutar un juego](docs/runtime.md), [MUN Shape](docs/shape.md) y
  [su movimiento](docs/shape-motion.md) (borrador), en inglés
- [Arquitectura](docs/architecture.md), [construcción de la imagen](os/README.md),
  [laboratorio](vm/README.md) (en inglés), [MUN Dev](docs/es/mun-dev.md) y
  [todos los documentos](docs/es/README.md)
- [Licencias](docs/licensing.md) (en inglés), [seguridad](SECURITY.es.md),
  [contribuir](CONTRIBUTING.es.md)

## Mapa del repositorio

| Ubicación | Responsabilidad |
| --- | --- |
| `services/` | La interfaz de la consola (MUN Shell), el servicio de tarjetas y biblioteca, el lanzador, el servicio de la pantalla frontal, y los ayudantes de red, mandos Bluetooth, hora y restablecimiento de la consola |
| `tools/` | `mun-card`, el paquete compartido de tarjetas y una caché de shaders de Vulkan para las ejecuciones de desarrollo |
| `os/` | Composición de la imagen de MUN OS: entradas fijadas, configuración de mkosi, scripts del constructor, los perfiles (el de la consola virtual y el de MUN Dev) |
| `vm/` | El laboratorio: máquinas de construcción, invitados de imagen, tarjetas virtuales, descargas, y un ciclo rápido para la interfaz |
| `mun` | La entrada de las herramientas: `./mun get`, `./mun play`, `./mun card`, `./mun dev` |
| `examples/` | Juegos de ejemplo y paquetes de MUN Shape |
| `tests/`, `scripts/` | Pruebas de regresión del ordenador y la comprobación de la documentación |
| `docs/` | Guías, contratos, arquitectura y referencia; traducciones al español en `docs/es/` |
| `.local/` | Ignorado: construcciones, invitados, imágenes de tarjetas, descargas |

`make check` (Python 3.9 o posterior, Make) ejecuta la comprobación de la
documentación, la comprobación de sintaxis de Python, las pruebas de
regresión del ordenador y, con un compilador de C, las pruebas de partidas
del juego de ejemplo: sin red y sin máquinas virtuales.

## Quién lo hace, y la licencia

MUN lo hace **Play MUN**, el estudio de **Iván Moreno Mendoza**, que fundó el
proyecto y mantiene MUN OS: revisa los cambios y decide qué entra en su
versión oficial. La obra propia de MUN OS es Copyright 2026 Iván Moreno
Mendoza, con licencia [Apache License 2.0](LICENSE) ([NOTICE](NOTICE)); las
contribuciones siguen siendo de sus autores y se licencian en los mismos
términos. Los componentes de terceros (tipografías, paquetes de Debian)
conservan sus propios términos. La Apache License no concede derechos sobre
los nombres y logotipos de MUN y Play MUN, ni sobre el arranque de MUN (el
código de su intro y su sonido), los sonidos de la interfaz o las escenas de
la pantalla frontal: todos sus derechos están reservados salvo lo que
permiten [sus propios términos](NAME-AND-LOGO.txt)
([licencias](docs/licensing.md), en inglés). Las versiones anteriores
distribuyeron los sonidos de la interfaz con la Apache License 2.0; esas
copias la conservan. MUN™ es una marca de Iván Moreno Mendoza.

Los textos de las licencias (`LICENSE`, `NOTICE`, `NAME-AND-LOGO.txt`) están
en inglés y son los que valen; este resumen no los sustituye.

El proyecto tuvo antes otro nombre. Los juegos que se empaquetaron entonces
llevan `neptune.toml`, guardan como `neptune-save/1` y reciben variables
`NEPTUNE_*`; la consola todavía los lee y los juega, y `mun-card convert`
hace una copia MUN si se le pide
([generaciones de nombres](docs/game-cards.md#naming-generations), en inglés).
