# Compatibilidad

[English](../compatibility.md) · **Español**

En tu ordenador corren tres cosas distintas, con necesidades distintas: jugar
con una imagen descargada, hacer tarjetas y construir una imagen.
«Comprobado» dice abajo cómo y dónde; también se dice qué no se ha probado.

## Jugar con una imagen descargada

`./mun get` y `./mun play` (o `./mun dev run`): Python 3.9 o posterior y QEMU
8.2 o posterior con su firmware UEFI de ARM64
([primeros pasos](getting-started.md#1-qué-necesitas)).

| Ordenador | Procesador de la consola | Sin pantalla (descarga, arranque, tarjeta, juego, apagado) | Ventana, teclado, sonido |
| --- | --- | --- | --- |
| macOS 27, Apple Silicon | Virtualizado (HVF) | Comprobado en un Mac (v0.1.0-dev.6, con MUN Collect y con la tarjeta vestida con Reef, cuyo movimiento debe reproducir el shell; v0.1.0-dev.5 y v0.1.0-dev.4) | La v0.1.0-dev.6: ventana y sonido (Cocoa, CoreAudio), manejada con el teclado virtual. En seis de siete arranques el registro de la consola dice que se perdió el sonido de la introducción, y tuvo que reabrir el dispositivo de sonido de vez en cuando. La v0.1.0-dev.5: su sonido grabado desde una consola sin pantalla; ventana, teclado y sonido (Cocoa, CoreAudio) con una construcción anterior de la versión preliminar. Comprobado en un Mac con la v0.1.0-dev.4 |
| macOS 15, ARM64 (la máquina virtual de GitHub) | Emulado: no hay HVF dentro de una VM | Comprobado en CI (v0.1.0-dev.6) | Sin probar |
| Linux x86_64, Ubuntu 24.04 | Emulado | Comprobado en CI (v0.1.0-dev.6) y en una máquina virtual (v0.1.0-dev.2) | Sin probar (GTK o SDL) |
| Linux ARM64, Ubuntu 24.04 | Emulado (sin `/dev/kvm` en ninguno de los dos) | Comprobado en CI (v0.1.0-dev.6) y en una máquina virtual (v0.1.0-dev.2) | Sin probar |
| Linux ARM64 con KVM | Virtualizado (KVM) | Sin probar | Sin probar |
| Windows Server 2025, x86_64 | Emulado, QEMU para Windows | Comprobado en CI (v0.1.0-dev.6) | Sin probar |
| Windows 11, ARM64 | Emulado, el QEMU ARM64 de MSYS2 | Comprobado en CI (v0.1.0-dev.6) | Sin probar |

«Comprobado en CI» es el flujo de trabajo Hosts del repositorio
(`.github/workflows/hosts.yml`) en las máquinas virtuales de GitHub:
descarga una versión preliminar como lo haría un jugador, arranca la consola,
inserta MUN Collect, lo juega y sale, retira la tarjeta y apaga, y otra vez
con la tarjeta vestida con Reef, cuyo movimiento debe reproducir el shell. Se
ejecuta sobre los archivos de cada versión preliminar, desde un borrador de
la versión, antes de publicarlos, y las notas de esa versión dan el
resultado: la v0.1.0-dev.6 pasó en los cinco ([su ejecución](https://github.com/Play-MUN/mun-os/actions/runs/50836996392)).
**La v0.1.0-dev.6.1 está pendiente** en todos los ordenadores de la tabla
hasta que el flujo se ejecute sobre sus archivos; no hereda ningún resultado
anterior. En
Windows comprueba además el canal de control de la consola: sus pruebas,
tres arranques seguidos y otra cuenta rechazada mientras el usuario de la
consola se conecta; y una carpeta de perfil con acentos y espacios en el
nombre, que se rechazó en los dos, con un mensaje que dice por qué: el
volumen de ninguna de las dos máquinas guarda nombres cortos (8.3) (con la
v0.1.0-dev.5, Windows 11 ARM64 aún la alcanzaba por su nombre corto)
([las herramientas de la consola virtual](../../vm/README.md), en inglés).
Dice que las herramientas y la imagen funcionan en
ese sistema; no mide la velocidad, y no se ha probado ningún ordenador físico
con Linux o Windows. Las consolas
emuladas son varias veces más lentas que las virtualizadas.

Dentro de la consola, los juegos arrancan en la resolución de la consola si
usan SDL u OpenGL, y los de framebuffer, al tamaño que tenía la pantalla al
arrancar ([ejecutar un juego](../runtime.md#display), en inglés).

La consola virtual dibuja con el renderizador por software de Qt Quick y
tiene teclado y puntero. Los mandos manejan los menús de MUN Shell
([MUN Shell, Controls](../../services/mun-shell/README.md#controls), en
inglés), lo que se ha probado solo en la placa de desarrollo (abajo): a una
consola virtual no se le ha pasado ninguno.

## Hacer tarjetas

`./mun card create`, `inspect`, `hash` y `convert` construyen y leen imágenes
de tarjeta en el anfitrión sin montarlas. Necesitan Python y e2fsprogs 1.47 o
posterior (`mke2fs`, `debugfs`).

| Ordenador | Estado |
| --- | --- |
| macOS, con `brew install e2fsprogs` | Comprobado |
| Linux, con el e2fsprogs de la distribución | Debería funcionar; las comprobaciones de las pull requests lo usan en Ubuntu |
| Windows | Sin soporte directo; usa WSL 2 (sin probar) |

Una versión preliminar ya trae sus tarjetas: para jugar no hace falta nada de
esto.

## Construir una imagen

`./mun dev build` compone la imagen con mkosi dentro de una VM constructora
desechable, a partir de entradas con versión fijada, y necesita Git, Make,
OpenSSH, QEMU, e2fsprogs, unos 10 GB de disco y red durante la construcción.

| Ordenador | Estado |
| --- | --- |
| macOS, Apple Silicon (HVF, `hdiutil` para la semilla del constructor) | Comprobado: la build de la v0.1.0-dev.4 tardó unos 10 minutos, con sus entradas ya descargadas |
| Linux ARM64 con KVM (`xorriso` para la semilla) | Las herramientas lo admiten; sin probar |
| Linux x86_64, o ARM64 sin KVM | El constructor se emula: horas; sin probar |
| Windows | Sin soporte; WSL 2 sin probar |

## Hardware

Todavía ningún hardware tiene soporte. MUN™ tendrá una sola configuración
de hardware con soporte oficial, sobre la Radxa Dragon Q6A.

MUN OS funciona en esa placa como **MUN Dev**, nuestro perfil de desarrollo,
que construyes tú (no se publica ninguna imagen): 1080p a 60 Hz por HDMI con
su GPU, sonido, mandos Bluetooth y una biblioteca en microSD.
[MUN Dev](mun-dev.md#qué-se-ha-comprobado) dice qué se comprobó allí, con
qué construcción, y qué queda pendiente. Es un perfil de desarrollo: nada de
lo comprobado en él certifica la consola montada.
