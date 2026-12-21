# MUN Dev: el perfil de la placa de desarrollo (experimental)

[English](../mun-dev.md) · **Español**

MUN Dev es cómo se desarrolla MUN™ OS en hardware real cuando una consola
virtual no basta: la Radxa Dragon Q6A (Qualcomm QCS6490, gráficos Adreno
643), la placa sobre la que se hace MUN, con una pantalla por HDMI, un mando,
red por cable y su ranura microSD. El perfil `q6a-dev` de la construcción de
imágenes hace MUN OS para ella.

**Todavía no es la consola.** La imagen dice lo que es (`environment =
"radxa-dragon-q6a"`, `release = false`), la consola montada tiene sus propias
piezas y su carcasa, y nada de esta página es una cualificación de
hardware. El perfil
es experimental: existe para que el sistema se encuentre con una GPU, una
pantalla, un sonido y una tarjeta reales, y cambia con ese trabajo.

## Qué hay, y qué no

- **El perfil, en código fuente.** Todo lo que hace la imagen está en
  [`os/mkosi/mkosi.profiles/q6a-dev/`](../../os/mkosi/mkosi.profiles/q6a-dev/):
  la imagen la construyes tú.
- **Ninguna imagen para descargar.** Una versión preliminar lleva solo la
  imagen de QEMU. Este perfil instala paquetes que Debian no tiene (el
  kernel de la placa, el firmware de su GPU y de su DSP de audio, su
  topología de audio, el firmware y el código del driver de su radio:
  [`pinned-packages.json`](../../os/mkosi/mkosi.profiles/q6a-dev/pinned-packages.json)
  nombra cada uno con su fuente), parte de ello firmware que no declara
  licencia propia, y `./mun dev sources` no reúne su código fuente
  ([paquetes fijados](../../os/README.md#pinned-packages), en inglés). Hasta
  que eso esté resuelto no se publica ninguna imagen de este perfil.
- **Ninguna promesa de soporte.** Es la placa que tenemos en la mesa, con
  las pantallas y las tarjetas que tenemos.

## Construir e instalar

```sh
./mun dev build --profile q6a-dev --name NOMBRE
```

El resultado es `mun-os-<versión>-radxa-dragon-q6a.img.xz` en
`.local/mun/builds/NOMBRE/`, el disco entero, con su `BUILD-INFO.json`
([construcción de la imagen](../../os/README.md#profiles), en inglés).
Escríbelo en la eMMC de la placa, o en una tarjeta microSD para arrancar
desde la ranura; se reemplaza todo lo que haya en el destino:

```sh
xz -dc mun-os-<versión>-radxa-dragon-q6a.img.xz | sudo dd of=/dev/DISPOSITIVO bs=4M conv=fsync
```

Nosotros escribimos la eMMC desde el sistema del fabricante arrancado de
una tarjeta microSD, y la leemos de vuelta contra la imagen. El firmware de
la placa debe arrancar la eMMC antes que la ranura para que una tarjeta en
la ranura la lea la consola y no se arranque. La placa que usamos tiene
el firmware 6.0.251230 en su flash SPI, el que traía; no lo hemos
actualizado. El perfil arranca con una entrada de arranque simple y no con
una imagen de núcleo unificada porque un informe sobre un firmware posterior
(6.0.260120) dice que este se reinicia con esas imágenes; no hemos probado
ninguna de las dos cosas en esta placa.

La imagen no lleva ninguna clave SSH: añade la tuya a
`/root/.ssh/authorized_keys` en el sistema instalado. La red por cable toma
dirección por DHCP, y resuelve nombres con los servidores DNS de esa misma
respuesta (`systemd-resolved`, para que el reloj encuentre su servidor de
hora); SSH solo acepta claves.

## Qué hace distinto el perfil

- **Kernel y arranque.** El kernel y el árbol de dispositivos de Radxa,
  arrancados con entradas de arranque de tipo 1; un menú oculto con entradas
  que muestran el arranque por HDMI, para diagnóstico (lo muestra una tecla
  mantenida al encender). Su entrada «MUN OS diagnostic» arranca la placa
  sin la interfaz y abre una línea de órdenes de root en tty1, por HDMI y
  con un teclado USB, sin contraseña (`systemd.debug_shell=tty1`,
  [`mkosi.postoutput`](../../os/mkosi/mkosi.profiles/q6a-dev/mkosi.postoutput)).
  Quien pueda mantener una tecla al encender tiene root: la entrada existe
  para una placa de desarrollo y no debe llevarse a una imagen de consola.
- **Pantalla.** El shell dibuja con la GPU (eglfs de Qt sobre KMS, freedreno
  de Mesa) a 1920x1080 y 60 Hz prefiera lo que prefiera la pantalla, y el
  kernel arranca también en ese modo. El enlace se limita a 8 bits por canal
  (el puente de DisplayPort a HDMI de la placa lava la entrada de 10 bits),
  y el límite se pone antes de mostrar nada.
- **El arranque.** La consola muestra la imagen de espera de MUN desde que
  el sistema puede dibujar, y después su arranque con sonido. El firmware de
  la placa espera 1 s una tecla al encender en vez de sus 5: es un ajuste
  del firmware, guardado en su flash, que la imagen impone en cada arranque
  (`/usr/lib/mun/board-firmware-wait`); F2 y F12 al encender siguen llegando
  a sus menús, y enmascarar `mun-board-firmware-wait.service` conserva otra
  espera.
- **Sonido.** Por HDMI, a través del DSP de audio de la placa. La tarjeta
  de sonido aparece unos 10 s después de arrancar (el kernel del fabricante
  espera 5 s una respuesta del DSP), así que el shell carga mientras tanto
  y su arranque espera al sonido, hasta 30 s (`MUN_SHELL_SOUND_WAIT`). La
  tarjeta de sonido aparece un momento antes de que se ponga su ruta a HDMI, y un
  dispositivo abierto entre medias suena hacia nada y falla: dentro de esa
  espera el shell solo abre el dispositivo cuando existe el archivo que
  escribe el script de la ruta de la placa
  (`MUN_SHELL_SOUND_READY=/run/mun-board-audio/route-set`, puesto por el
  añadido del perfil a la unidad del shell). A un DSP cuyos servicios no
  llegan a Linux se le reinicia el enlace una vez. No se restaura ningún estado
  guardado del mezclador: en esta placa esa restauración apagaba la ruta a
  HDMI.
- **Tarjetas.** Una imagen de tarjeta escrita entera en una tarjeta
  microSD se lee como tarjeta en la ranura de la placa (`MUN_CARDD_SLOTS`,
  [servicio de tarjetas](../../services/mun-cardd/README.md), en inglés).
- **Red.** El enlace por cable se mantiene fuera de los estados de ahorro de
  PCIe L1.1 y L1.2. Aun así puede caerse: ver *Límites conocidos*.
- **Soporte.** Un volcado de diagnóstico en la partición de arranque en
  cada arranque y apagado, y una línea por arranque sobre cómo arrancó la
  consola (tiempos, sonido, arranque, unidades fallidas), que se lee por SSH
  con `/usr/lib/mun/board-report`.

El [`mkosi.conf`](../../os/mkosi/mkosi.profiles/q6a-dev/mkosi.conf) del
perfil dice por qué está cada cosa.

## Qué se ha comprobado

Hicimos estas pruebas en una Q6A con una persona delante de la pantalla.
El `BUILD-INFO.json` de cada imagen identifica su commit. Las pruebas de
noviembre corresponden a compilaciones anteriores. Las del 20 de diciembre que
se detallan a continuación cubren el sistema de la v0.1.0-dev.6.

| Qué | Estado |
| --- | --- |
| Llegada de una tarjeta, navegación, jugar a MUN Collect y volver, un guardado escrito en la tarjeta física, retirada segura y brusca | Comprobado el 13 de noviembre de 2026, con una imagen anterior instalada en la eMMC |
| Reef detrás de los menús (el movimiento de MUN Shape), atenuación a los diez minutos, *Reducir movimiento* | Comprobado el mismo día: 33,6 minutos en marcha sin ningún reinicio del shell ni de los servicios, con la pantalla atenuada a los diez. En esa prueba no se registraron los tiempos de fotograma y no dice nada de una tasa de fotogramas: lo medido en esta placa, donde el movimiento no mantiene 60 fotogramas por segundo, está en [dónde está el movimiento](../shape-motion.md#where-it-stands), en inglés |
| Arranque: un solo cambio de imagen tras el del firmware, imagen de espera, sonido desde su primera nota | Comprobado el 14 de noviembre de 2026 en tres tipos de arranque (tras desenchufar, tras un corte de corriente, con el botón), con un televisor; con el shell y los archivos de placa del candidato de noviembre sobre la instalación anterior |
| La imagen de un candidato anterior instalada entera, y un recorrido sobre ella | Comprobado el 16 de noviembre de 2026: construcción `20261115T203329Z-4fcdda77249c` (commit `4fcdda7`) instalada entera en la eMMC y leída de vuelta; arranque (imagen y sonido), Reef en Home, una tarjeta metida y sacada con la placa en marcha, retirada segura, jugar a MUN Collect y volver, un guardado escrito en la tarjeta y apagado desde el menú. El cambio de resolución y la lectura del guardado tras una nueva inserción no formaron parte de ese recorrido |
| Instalación del 20 de diciembre de 2026 | Instalamos `20261220T125618Z-3be61b834089` en el SSD NVMe y verificamos la imagen al releerla. La compilación partió del mismo árbol que `75ec2bd`. Los únicos cambios posteriores para la v0.1.0-dev.6 fueron de documentación y herramientas para el ordenador. |
| Arranque y apagado | El sistema registró cuatro arranques de unos 17 s cada uno, sin servicios fallidos. Tres siguieron a un apagado completo, uno automático tras dos horas sin uso y dos desde el menú. |
| Mando y red | El mando se reconectó tras cada arranque. También volvimos a emparejarlo en Configuración › Mandos. Funcionaron Ethernet y la sincronización de la hora por red. |
| Juego y partidas | En el primer lanzamiento de un juego de prueba de Godot 3.6.3 (`linux-arm64-gl-v0`), el lanzador registró la primera imagen a los 1,75 s. El juego recuperó su partida después de cada apagado y tras *Restablecer configuración*. Mantener pulsado el botón del sistema durante la partida cerró el juego. |
| Pantalla frontal | El servicio del panel registró 57 fotogramas enviados y 0 descartados en el juego de prueba. Tampoco registró descartes en las escenas de la consola. |
| Fuera de las pruebas de diciembre | Arrancar sin pantalla frontal, lanzar un juego 20 veces seguidas, mantener pulsado el botón del sistema durante la carga, *Restablecer consola*, probar los dos extremos del volumen y desconectar el televisor con la consola en marcha. |
| Un arranque sin dispositivo de sonido | Pendiente en la placa; lo cubren las comprobaciones del propio shell |
| Pantallas | Un monitor 1080p, un monitor 3440x1440 (el shell a 1080p) y un televisor, todos por HDMI |
| Mandos | Un mando, un GameSir Nova Lite por Bluetooth, manejó los menús en esta placa con una imagen de laboratorio anterior, con el Bluetooth configurado a mano. Desde la v0.1.0-dev.6, Configuración › Mandos los empareja ([`services/mun-bluetooth`](../../services/mun-bluetooth/README.md), en inglés): en diciembre de 2026 un mando de tipo DualShock 4, emparejado ahí con la compilación `20261213T193241Z-a1478649703b` y los archivos de Bluetooth instalados a mano, volvió por sí solo unos 14 s después de un encendido en frío y envió un informe cada 9 ms (mediana; 26 ms como máximo en 150 s). Un mando de un tipo, en una placa |

## Límites conocidos

- Los 5 s que el kernel del fabricante espera al DSP de audio forman parte
  de cada arranque.
- El reinicio del enlace de un DSP cuyos servicios no llegan se hizo a mano
  en el único arranque que lo necesitó; el automático aún no se ha
  encontrado con un arranque así.
- **La red por cable puede caerse.** En nuestra placa, en su carcasa, el
  enlace por cable se cayó con la placa en marcha, en momentos en que se
  tocaba la placa (al meter o sacar una tarjeta, el botón de encendido) y
  una vez sin ninguna tarjeta (16 de noviembre de 2026). El kernel registra
  errores de *completion timeout* en el PCIe de la red, y el enlace vuelve
  en el siguiente arranque. La causa sigue sin determinarse. La consola
  sigue funcionando: tarjetas, juegos y guardados van bien.
- Hasta que llega a un servidor de hora, el reloj de la consola puede ir
  mal: el 20 de diciembre de 2026 nuestra placa arrancó con una fecha de
  2147 hasta que la red por cable trajo la hora, que luego se escribió en
  el reloj de la placa. No se ha comprobado si ese reloj mantiene la hora
  con la placa apagada.
- El sonido es solo por HDMI. El driver y el firmware de la radio están en
  la imagen, y el Wi-Fi se conecta a redes desde Configuración › Red, y los
  mandos Bluetooth se emparejan desde Configuración › Mandos; en esta placa
  cada uno se ha comprobado con una red y un mando, nada más.
- Los cortes de corriente se han sobrevivido, no estudiado: nada de esto
  establece qué conserva una tarjeta o el disco del sistema después de uno.
- Estas cifras corresponden solo a la Q6A y a las configuraciones probadas aquí.
