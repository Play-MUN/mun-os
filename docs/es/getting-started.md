# Primeros pasos

[English](../getting-started.md) · **Español**

Ejecuta MUN™ OS en tu ordenador como consola virtual: recorre su interfaz,
inserta una tarjeta, juega, guarda, retira la tarjeta con seguridad y
continúa más tarde, y después mira cómo un juego viste la consola con MUN
Shape. No hace falta compilar nada: descargas las herramientas y una imagen
ya hecha. Dónde se ha comprobado cada paso está en
[compatibilidad](compatibility.md).

## 1. Qué necesitas

Para jugar: Python 3.9 o posterior, QEMU 8.2 o posterior (su
`qemu-system-aarch64`, `qemu-img` y el firmware UEFI de ARM64) y unos 1,5 GB
de disco libre.

- **macOS**: `brew install qemu` ([Homebrew](https://brew.sh)). El `python3`
  del sistema sirve.
- **Debian o Ubuntu**: `sudo apt install qemu-system-arm qemu-utils
  qemu-efi-aarch64 python3`, y `qemu-system-gui` para la ventana. Otras
  distribuciones empaquetan los mismos programas; el firmware suele llamarse
  AAVMF o edk2-aarch64.
- **Windows en un ordenador x86_64**: [QEMU para Windows](https://www.qemu.org/download/#windows)
  (su instalador pone el firmware junto a `qemu-system-aarch64.exe`; las
  herramientas también lo buscan en `C:\Program Files\qemu`) y Python de
  [python.org](https://www.python.org/downloads/windows/). Ejecuta las
  herramientas como `py mun …`.
- **Windows en un ordenador ARM64**: QEMU para Windows está hecho para x86_64
  y ahí no puede ejecutar la consola. Usa la build ARM64 de
  [MSYS2](https://www.msys2.org): en su shell CLANGARM64, `pacman -S
  mingw-w64-clang-aarch64-qemu mingw-w64-clang-aarch64-qemu-image-util` (las
  herramientas también lo buscan en `C:\msys64\clangarm64\bin`), y Python de
  python.org.

Las secciones 2 a 6 no necesitan nada más. La sección 7, MUN Shape, hace una
tarjeta, y las herramientas de tarjetas necesitan además e2fsprogs 1.47 o
posterior: `brew install e2fsprogs` en macOS, el paquete `e2fsprogs` en
Linux; en Windows, WSL 2 (sin probar). Construir la imagen necesita todavía
más ([abajo](#construir-la-imagen-tú-mismo)).

## 2. Las herramientas

**Antes de nada, comprueba que la versión ha salido.** Esta página es de la
v0.1.0-dev.6.1 y sus órdenes la necesitan. Si la
[página de versiones](https://github.com/Play-MUN/mun-os/releases) todavía no
la muestra, sigue
[la guía de la v0.1.0-dev.6](https://github.com/Play-MUN/mun-os/blob/v0.1.0-dev.6/docs/es/getting-started.md),
tanto para las herramientas como para la imagen.

Las herramientas son este repositorio. O lo clonas:

```sh
git clone --branch v0.1.0-dev.6.1 https://github.com/Play-MUN/mun-os.git
cd mun-os
```

o descargas el archivo *Source code* de una
[versión preliminar](https://github.com/Play-MUN/mun-os/releases) y lo
descomprimes. Cuando puedas, usa las herramientas de la misma versión que la
imagen.

## 3. La imagen

Una versión preliminar trae la imagen, su registro (`BUILD-INFO.json`),
cuatro tarjetas (MUN Collect, el pequeño juego de prueba de MUN OS; MUN
Collect vestido con el ejemplo `sea` de MUN Shape; MUN Collect vestido con
Reef, el ejemplo del movimiento de MUN Shape; y la MUN Test Card), los
textos de las licencias y `release.json`, que lista esos archivos con su
tamaño y su SHA-256. No trae más juegos que estos ejemplos. Una versión
preliminar anterior tiene las páginas de su propia etiqueta. Si ya tienes
una versión preliminar, lee antes
[Si vienes de una versión anterior](#si-vienes-de-una-versión-anterior).
Pásale a `./mun get` la dirección de su `release.json`:

```sh
./mun get https://github.com/Play-MUN/mun-os/releases/download/v0.1.0-dev.6.1/release.json
```

Descarga cada archivo, lo comprueba contra `release.json` e instala la imagen
en `.local/mun/builds/` y las tarjetas en `.local/gamecards/`. Una descarga
interrumpida continúa si vuelves a ejecutar la misma orden. Una tarjeta que
ya existe nunca se sustituye (puede tener tus partidas). En Windows:
`py mun get …`.

Antes de traer nada compara lo que queda por descargar y descomprimir con
el espacio libre del disco, y lo dice si no alcanza. Rechaza una descarga
que no puede someter a sus reglas, diciendo el motivo: una dirección que
redirige de https a http sin cifrar; un `release.json` con nombres de
archivo que un ordenador no distinguiría o con tamaños que ninguna
versión tiene; una imagen que no se contiene entera a sí misma (una que
leería otro archivo de tu ordenador como su disco). Nada de eso ocurre con
una versión de la página de versiones.

### Si vienes de una versión anterior

Tus tarjetas y las partidas que guardan sirven tal cual: una partida guardada
con la v0.1.0-dev.5 o la v0.1.0-dev.6 continúa en la v0.1.0-dev.6.1. Antes de
empezar, retira las tarjetas y apaga las consolas virtuales. En la carpeta
anterior, usa `./mun dev list` y anota el nombre de la consola a la que
quieras volver. Puede ser `play` u otro nombre que hayas elegido.

1. **Si usaste Git**, actualiza las herramientas en el clon que ya tienes.

   ```sh
   git fetch --tags
   git checkout v0.1.0-dev.6.1
   ```

   **Si descargaste un archivo de código fuente**, omite las órdenes de Git.
   Conserva la carpeta anterior. Desempaqueta el archivo nuevo en otra carpeta
   y copia los archivos de tarjeta (`*.img`) de `.local/gamecards/` a la misma
   ruta en la carpeta nueva. Crea la carpeta si hace falta. No sobrescribas
   ninguna tarjeta. A partir de ahora cada copia guarda su progreso por
   separado. Continúa en la carpeta nueva.

2. Si vienes de la v0.1.0-dev.6, pasa al paso 3: su Reef es el de esta
   versión. Si vienes de la v0.1.0-dev.5, instalar nunca sustituye una
   tarjeta, así que conservarías el Reef anterior. Para tener el de esta
   versión, cambia el nombre del tuyo **antes** de instalar. Esto no cambia
   nada si ya hay un `reef-dev5.img`:

   ```sh
   test -e .local/gamecards/reef-dev5.img || mv -n .local/gamecards/collect-reef.img .local/gamecards/reef-dev5.img
   ```

   En Windows, `ren .local\gamecards\collect-reef.img reef-dev5.img`, que
   rechaza un nombre ya ocupado.

3. Instala la imagen con la orden `./mun get` de arriba.

4. Arranca la imagen nueva en una consola propia. La orden que muestra
   `./mun get` al terminar la abre con la tarjeta de MUN Collect. Para seguir
   esta página desde el principio sin tarjeta, usa la orden de abajo. Si
   ya tienes una consola llamada `dev61`, elige otro nombre. `./mun dev list`
   muestra el nombre con que se instaló la imagen nueva (`d<mes><día>-<hora>`
   de su build, salvo que elijas uno con `./mun get … --name NAME`):

   ```sh
   ./mun play --build NAME --guest dev61
   ```

Ese es el `./mun play` de la sección 4: sigue desde ahí. Usa `--guest dev61`
también en las órdenes de más abajo, y `dev61` donde digan
`play` (`./mun dev vm dev61 card-attach collect`, `.local/mun/guests/dev61/`).
La consola anterior se queda como estaba, con sus propios ajustes y lo que
hubiera guardado en la propia consola. [Qué esperar al actualizar y cómo
volver](after-dev6.md#si-vienes-de-la-v010-dev6).

## 4. Arranca la consola y recórrela

```sh
./mun play
```

La consola se abre en una ventana, con sonido por la salida del propio
ordenador (comprobado en macOS por ahora: [compatibilidad](compatibility.md)).
La ventana tiene el teclado mientras está delante:

| Tecla | En la consola |
| --- | --- |
| Flechas | Moverse |
| Intro (o A) | Elegir, entrar |
| Esc (o B) | Volver |
| Inicio (Home), mantenida dos segundos | Salir de un juego, también si no responde |

En un portátil Mac, Inicio es **Fn** + flecha izquierda. Lo que el juego no
hubiera guardado se pierde.

La primera vez, la consola pide su idioma y si quieres conexión a internet.
*No* tiene el foco: MUN no necesita conexión para jugar, y
*Configuración* › *Red* lo cambia después. Una última pantalla dice que toca
jugar: Intro sigue adelante.

![El primer arranque: ¿Quieres conexión a internet? MUN no necesita conexión para jugar; Sí, y No con el foco](../images/internet.es.jpg)

Después, Inicio, que muestra el último juego al que se jugó, o uno nuevo, con
*Jugar* o *Continuar*; en una consola nueva y sin tarjeta dice que está lista
para jugar. Abajo, un arco: **Juegos** (la biblioteca y la tarjeta
de la ranura), **Universo** (lo que vendrá, en construcción), **Inicio**,
**Configuración** y **Apagar**, que
apaga la consola limpiamente y cierra la ventana; cerrar tú la ventana es
desenchufarla. **Reiniciar** está un paso más allá de *Apagar* y aparece al
acercarte. La línea de arriba dice la red (*Sin conexión*: la consola no
necesita ninguna), la fase de la luna y la hora.

![Inicio en la consola virtual: Reef, el último juego al que se jugó, con Jugar, su mar de coral en movimiento detrás, y el arco abajo con Juegos, Universo, Inicio, Configuración y Apagar](../images/home.es.jpg)

![Universo, en construcción: cuatro portadas, una tienda, un catálogo, un lugar para crear y una comunidad, con la de la tienda enfocada](../images/universe.es.jpg)

*Configuración* tiene *Pantalla* (la resolución, que la ventana sigue),
*Sonido*, *Mandos*, *Almacenamiento*, *Red*, *Apariencia*, *Privacidad*,
*Idioma y hora* (español o inglés) y *Sistema*. *Almacenamiento* y
*Privacidad* dicen *No disponible todavía*, y la consola virtual no tiene
adaptador de Bluetooth ni de Wi-Fi: son para [MUN Dev](mun-dev.md). *Sistema* ›
*Restablecer ajustes* conserva el idioma; *Restablecer la consola* la
devuelve a su primer día: no se toca nada de una tarjeta.

![Configuración en la consola virtual, en Pantalla: las secciones a la izquierda y los ajustes de la pantalla a la derecha](../images/settings.es.jpg)

## 5. Pon MUN Collect y juega

Con Inicio en pantalla, desde un segundo terminal en la misma carpeta:

```sh
./mun dev vm play card-attach collect
```

Eso pone `.local/gamecards/collect.img` en la ranura de la consola, como lo
haría una mano. La consola lee la tarjeta y la comprueba, y **Juegos**
muestra MUN Collect. Elígelo: se abre su **prepantalla**, compuesta como
Inicio compone un juego: su título y la fila propia del juego (*Jugar* y
*Retirar con seguridad*) junto a su carátula. **Intro** es Jugar.

En MUN Collect las flechas mueven el cuadrado, **S** guarda en la tarjeta
(«PARTIDA GUARDADA»; los textos del propio juego están en español) y
**Esc** termina el juego. La consola vuelve a la prepantalla y no pregunta
nada: *Jugar* tiene el foco, así que **Intro** volvería a abrir el juego. A
partir de un minuto de partida, un aviso dice cuánto has jugado y se va solo.
Solo un problema, del juego o de su partida, abre un diálogo: **Intro** lo
cierra.

## 6. Retírala con seguridad y continúa más tarde

En la prepantalla elige **Retirar con seguridad**: la consola termina con la
tarjeta y la suelta, y la ventana la saca de la ranura enseguida. **Esc**
vuelve al arco; **Apagar** cierra la consola.

Más tarde, la tarjeta entra al arrancar la consola:

```sh
./mun play --card collect
```

Elígelo en Juegos y juega: MUN Collect dice «PARTIDA RECUPERADA» y el
cuadrado está donde lo guardaste. La partida está en la tarjeta
(`.local/gamecards/collect.img`), no en la consola: otra consola, u otra
construcción, sigue desde ella.

Cuando termines, **Esc** termina el juego; retira la tarjeta como antes y
elige **Apagar**. La sección siguiente arranca una consola propia.

## 7. Mira MUN Shape

Un juego puede vestir su prepantalla con su propia identidad: colores, un
mundo detrás de su fila, transiciones y sonidos, desde un paquete de
recursos que la consola dibuja con su propio código. Con e2fsprogs (sección
1), una orden muestra un ejemplo:

```sh
./mun dev shape examples/shape/sea --window
```

Se abre en una ventana una consola propia (el invitado `shape`, creado la
primera vez a partir de tu imagen más reciente) con una tarjeta desechable:
tu MUN Collect vestido con el ejemplo `sea`. Elígelo en Juegos y su
prepantalla está bajo el agua. Juégalo, vuelve, retíralo; *Apagar* termina la
prueba. Tus propias tarjetas solo se leen. El otro ejemplo es
`examples/shape/paper`.

Sin e2fsprogs, la tarjeta ya vestida de la propia versión muestra lo mismo:
`./mun play --card collect-sea` (se instala como
`.local/gamecards/collect-sea.img` junto a MUN Collect, con partidas
propias).

La imagen de esta versión también reproduce el movimiento de MUN Shape, un
borrador experimental
([movimiento de MUN Shape](../shape-motion.md#trying-it), en inglés), y trae
su ejemplo: `collect-reef`, MUN Collect vestido con Reef, un mar que se
mueve detrás de la prepantalla. *Reducir movimiento* deja la escena quieta.
Instalar una versión nunca sustituye una tarjeta que ya tengas.

```sh
./mun play --card collect-reef
```

![Una prepantalla vestida con Reef: un mar de coral con su portal abierto bajo la hora, el título y Jugar](../images/opening.es.jpg)

*Configuración* › *Apariencia* › *MUN Shape* (Completo, Solo colores,
Desactivado) y *Reducir movimiento* cambian cuánto ves.

![Configuración, en Apariencia: MUN Shape en Completo y Reducir movimiento desactivado](../images/settings-appearance.es.jpg)

[Mira MUN Shape en acción](guides/see-shape-in-action.md) muestra cómo se
hace un paquete así y en qué fijarse; [viste la consola con tu
juego](guides/shape-your-game.md) hace uno tuyo.

## Dónde está cada cosa

| Ruta | Qué |
| --- | --- |
| `.local/mun/builds/<name>/` | Una imagen instalada, su `BUILD-INFO.json`, sus licencias |
| `.local/mun/guests/<name>/` | El disco, los registros y las capturas de una consola virtual (`./mun play` usa `play`) |
| `.local/gamecards/*.img` | Las tarjetas, con sus partidas |

`./mun dev list` lista las builds y las consolas. `./mun play --build NAME
--guest NAME` arranca otra consola sobre otra imagen; una consola queda
ligada a la imagen con la que se creó.

## Si algo va mal

- *No ARM64 UEFI firmware found*: instala el paquete del firmware de arriba,
  o indica el archivo con `MUN_VM_FIRMWARE`.
- *QEMU … has no virtio-sound device*: QEMU es anterior a la 8.2; actualízalo
  o arranca con `--audio off`.
- En Windows ARM64, *QEMU's x86_64 build, which cannot run the console*: usa
  la build ARM64 de MSYS2, de arriba.
- Los registros de la consola: `./mun dev vm play shell-log`, `launchd-log`,
  `cardd-log`; su consola serie: `.local/mun/guests/play/console.log`.
- Algo poco claro o equivocado en estos pasos: dilo en una
  [incidencia](https://github.com/Play-MUN/mun-os/issues/new/choose); eso
  también ayuda.

## Construir la imagen tú mismo

Construir es aparte de jugar y necesita más: un Mac con Apple Silicon (las
herramientas de línea de órdenes de Xcode, Python y `brew install qemu
e2fsprogs`), o un ordenador ARM64 con Linux y KVM (Git, Make, OpenSSH, QEMU,
e2fsprogs, `xorriso`; aún sin probar). Windows no construye (usa WSL 2). Una
build se ejecuta en una VM constructora desechable, descarga sus entradas con
versión fijada de una instantánea fechada de Debian y ocupa unos 10 GB de
disco:

```sh
make check                        # las comprobaciones del anfitrión
./mun dev build --name one        # → .local/mun/builds/one/, con los juegos de ejemplo junto a la imagen
./mun card create mycollect --variant game --game .local/mun/builds/one/games/mun-collect/mun-collect
./mun play --build one --guest mine --card mycollect
```

Una build deja sus juegos junto a la imagen, no en tarjetas: la tercera línea
hace una tarjeta de MUN Collect con la copia de esta build
([crear una tarjeta](guides/create-game-card.md) lo explica).

Cómo se compone una imagen y qué registra una build:
[construcción de la imagen](../../os/README.md) (en inglés). Consolas en
segundo plano, teclas y capturas desde un script, inserción de tarjetas
virtuales: [laboratorio](../../vm/README.md) (en inglés).
