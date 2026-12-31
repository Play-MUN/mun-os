# Qué ha cambiado en la v0.1.0-dev.6.1

[English](../after-dev6.md) · **Español**

Lo nuevo desde la
[v0.1.0-dev.6](https://github.com/Play-MUN/mun-os/releases/tag/v0.1.0-dev.6)
y lo que corrige. La descarga de la v0.1.0-dev.6 y su etiqueta se quedan como
se publicaron. Mientras la v0.1.0-dev.6.1 no esté en la
[página de versiones](https://github.com/Play-MUN/mun-os/releases), solo tiene
estos cambios una imagen construida desde este código
([construir una imagen](../../os/README.md), en inglés).

- [Lo nuevo](#lo-nuevo) y [lo corregido](#lo-corregido).
- [Vulkan, en beta](#vulkan-en-beta): qué permite ya y qué no todavía.
- [Si vienes de la v0.1.0-dev.6](#si-vienes-de-la-v010-dev6): qué se
  conserva y cómo volver.
- [Qué se ha comprobado y dónde](#qué-se-ha-comprobado-y-dónde).

| | v0.1.0-dev.6 | v0.1.0-dev.6.1 |
| --- | --- | --- |
| Juegos que dibujan en el framebuffer, o con SDL2 y OpenGL | Sí | Sí, los mismos dos perfiles |
| Juegos que dibujan con Vulkan 1.3 | No | [En beta](#vulkan-en-beta) |
| El ejecutable de un juego | Hasta 64 MiB | Hasta 192 MiB |
| La memoria que tiene un lanzamiento para sus archivos | 128 MiB | 256 MiB |
| Un juego sabe el idioma de la consola | No | Sí |
| La biblioteca, las partidas, MUN Shape y su movimiento | Sí | Sí, con los mismos formatos |

## Lo nuevo

- **El primer arranque se cuenta como un alunizaje.** Una consola sin nada con
  que manejarla dice «Acabas de alunizar.» y cómo conectar un mando, por cable o
  por Bluetooth; la consola virtual tiene su teclado y empieza en la pantalla
  siguiente. Después vienen el idioma y si quieres conexión a internet, con
  *No* en el foco como antes, y una última pantalla, el gran salto, que no
  pregunta nada. Si la consola no puede conservar la respuesta, lo dice y se
  puede jugar igual: cuando no puede asegurar que internet está apagado,
  vuelve a preguntarlo en el siguiente arranque
  ([MUN Shell](../../services/mun-shell/README.md#the-stage), en inglés).
- **Inicio gira en torno al juego de quien juega.** Muestra el último, dónde
  está, cuándo se jugó por última vez y cuánto tiempo en total, con
  *Continuar* cuando la consola tiene anotada una partida de esa copia y
  *Jugar* cuando no. Detrás, el mundo del propio juego, en movimiento si se
  mueve, o su portada
  ([MUN Shell](../../services/mun-shell/README.md#the-stage), en inglés).
  Mientras Inicio pide un mando, ese mundo se queda quieto.
- **Universo** muestra lo que tendrá: una tienda, un catálogo, un lugar para
  crear y una comunidad. Nada de eso se abre todavía, y lo dice.
- **Reiniciar** está un paso más allá de *Apagar*, en el arco.
- **Los avisos** dicen lo que no necesita respuesta y se van solos: cuánto se
  ha jugado, que una microSD está lista y cuántos juegos trae, que se perdió
  la conexión y que a un mando le queda un 15 % de batería o menos. Los dos
  últimos son para [MUN Dev](mun-dev.md): la consola virtual no tiene red ni
  Bluetooth.
- **Un mando que se ha ido se vuelve a pedir sin tapar lo que había en la
  pantalla**, con su botón central; antes, eso ocupaba la pantalla entera.
- **Vulkan 1.3, en beta**, con un perfil propio
  ([más abajo](#vulkan-en-beta)).
- **Un juego de ese perfil puede tener una caché.** Lo que su motor compila en
  una sesión puede estar ahí en la siguiente, si la consola tiene sitio; un
  juego debe arrancar también sin ella
  ([caché](../runtime.md#cache), en inglés).
- **Un juego sabe el idioma de la consola**, en `MUN_LANGUAGE`
  ([entorno](../runtime.md#environment), en inglés).
- **Al volver de un juego** no se pregunta nada. Un aviso dice cuánto se ha
  jugado, a partir de un minuto; un problema con el juego o con su partida se
  cuenta en un diálogo, y que un juego haya guardado le toca decirlo al juego
  ([partidas](../saves.md#what-the-player-is-told), en inglés). *Jugar* tampoco
  tiene ya un sonido propio: lo siguiente que se oye es el juego.
- **Juegos más grandes.** El ejecutable de un juego puede ocupar hasta
  192 MiB; eran 64 ([límites](../runtime.md#bounds-and-their-reasons), en
  inglés).

## Lo corregido

| En la v0.1.0-dev.6 | En la v0.1.0-dev.6.1 |
| --- | --- |
| En un Mac, la introducción de la consola virtual se ve a menudo sin su sonido | Conserva su sonido ([MUN Shell](../../services/mun-shell/README.md), en inglés) |
| De un juego que se bloquea en una consola virtual no se puede salir con el teclado | Se sale manteniendo Inicio (Home) dos segundos ([el botón del sistema](../runtime.md#on-a-virtual-console), en inglés) |
| Un juego cerrado con el botón del sistema no es el último juego de Inicio | Lo es, y un lanzamiento cancelado no ocupa su lugar ([ejecutar un juego](../runtime.md#the-system-button), en inglés) |
| El botón del sistema puede no oírse si se pulsa justo después de Jugar | Se atiende desde que se acepta el lanzamiento ([el botón del sistema](../runtime.md#the-system-button), en inglés) |
| No queda registrado cómo terminó un juego que cerró el lanzador | El registro del lanzamiento tiene la etapa `stopped`; también dice dónde estaba un juego de la biblioteca (`storage`) ([registro](../runtime.md#launch-record), en inglés) |
| Inicio dice que un juego no está disponible cuando su almacenamiento no está puesto | Dice que el juego está en una microSD que no está puesta |
| Con la consola encendida, Inicio sigue pidiendo la tarjeta del último juego después de ponerla | Ofrece el juego |
| Un medio que la consola no sabe leer, como uno sin formato, puede agotar la memoria del servicio de tarjetas | Se rechaza al momento, por no ser ext4 |
| Sobre un mundo claro apenas se leen la hora, el nombre del juego y la marca de MUN | Van sobre el color de placa del propio juego, y las palabras de la fila mantienen su contraste con cualquier paleta ([MUN Shape](../shape.md#contrast), en inglés) |
| *Retirar con seguridad* no está en la página de un juego cuyo paquete está en una microSD | Está; la consola suelta primero el juego y después la microSD ([la biblioteca](../library.md), en inglés) |
| La primera partida de un juego falla con la consola llena sin decir que el motivo es el espacio, y la interfaz nunca lo dice | Las dos dicen que no queda espacio, y dónde ([partidas](../saves.md), en inglés) |
| El barrido de mantenimiento de la pantalla frontal puede gastarse en el momento en que termina una partida larga, y no se ve hasta el siguiente | Uno interrumpido sigue pendiente y cruza después ([mun-displayd](../../services/mun-displayd/README.md), en inglés) |
| La introducción puede perder algunos fotogramas mientras arrancan los servicios de la consola | Tiene más de ellos dibujados de antemano ([MUN Shell](../../services/mun-shell/README.md), en inglés) |
| *¿Restablecer los ajustes?* se abre en Restablecer | Se abre en Cancelar |
| `./mun get` termina con una orden que abre la versión anterior | La orden abre la que ha instalado |
| Algunos mensajes nombran el lanzador, o dicen lo que ya no ocurre | Dicen lo que ocurre, con las palabras de quien juega |
| En MUN Dev, un juego en marcha no encuentra un mando que se va y vuelve | Lo encuentra, y se vuelve a manejar con él ([ejecutar un juego](../runtime.md#what-the-game-gets), en inglés) |
| En MUN Dev, un mundo hecho de muchos planos, como el de Reef, se dibuja entero, plano sobre plano, con sus partes vacías | Solo se dibuja lo que se ve de cada plano ([MUN Shell](../../services/mun-shell/README.md), en inglés) |

## Vulkan, en beta

Un juego del perfil nuevo `linux-arm64-wayland-v0` dibuja con Vulkan 1.3 en
una ventana. En MUN Dev usa la GPU de la placa. En la consola virtual se
dibuja con el procesador, que basta para probarlo y no para juzgar su
velocidad.

- **Funciona y no está cerrado.** Su nombre, sus bibliotecas y sus límites
  pueden cambiar antes de ser definitivos, y quizá haya que volver a hacer un
  paquete creado hoy para él
  ([ejecutar un juego](../runtime.md#runtime-profiles), en inglés).
- **Está para probarlo.** `mun-card create --variant game-wayland` crea un
  paquete suyo con las herramientas de esta versión. Los otros dos perfiles
  siguen como estaban.
- **La v0.1.0-dev.6 no lo admite.** Sus herramientas dicen que el perfil no es
  compatible y su consola no muestra el juego; el paquete se queda como
  estaba.

## Si vienes de la v0.1.0-dev.6

Los pasos están en
[primeros pasos](getting-started.md#si-vienes-de-una-versión-anterior). Esto es
lo que puedes esperar:

- **Tus tarjetas y sus partidas te siguen valiendo.** Instalar nunca sustituye
  una tarjeta que ya tienes, y un paquete hecho para la v0.1.0-dev.6 se juega
  tal cual.
- **La imagen nueva arranca en una consola propia**, desde el primer arranque:
  su idioma, sus ajustes y nada guardado en ella. Lo que la consola anterior
  guarda en sí misma se queda allí: sus ajustes y las partidas de los juegos
  de su biblioteca, incluidos los que están en una microSD
  ([dónde viven las partidas](../library.md#saves), en inglés). Nada los pasa
  a la nueva.
- **Si insertas una tarjeta entera con una partida**, Inicio puede decir
  *Jugar* hasta que vuelvas a guardar. El juego puede leer la partida de la
  tarjeta. Un paquete de la biblioteca usa las partidas de la consola en la
  que lo abres.
- **Para volver atrás**, retira las tarjetas y apaga ambas consolas virtuales.
  - **Con Git.** En el mismo clon ejecuta `git checkout v0.1.0-dev.6`
    (o `git checkout v0.1.0-dev.5` para esa versión). Las dos versiones
    usan los mismos archivos de tarjeta.
  - **Con el archivo de código fuente.** Vuelve a la carpeta anterior.
    Si quieres llevarte una partida más reciente de una tarjeta entera,
    copia el archivo `.img` de esa tarjeta desde la carpeta nueva a
    `.local/gamecards/` de la anterior con un nombre libre, por ejemplo
    `collect-bis.img`. Conserva el original.
  - En la versión anterior usa `./mun play --guest NOMBRE` con el nombre
    que anotaste. `./mun play` a secas elige `play`. Para insertar la copia
    del ejemplo, añade `--card collect-bis`. Un juego del perfil de Vulkan
    o con un ejecutable de más de 64 MiB necesita la v0.1.0-dev.6.1.
- **En MUN Dev no se actualiza sobre lo que hay.** Una imagen se escribe encima
  de todo su almacenamiento, con los juegos y las partidas guardados en la
  consola incluidos ([MUN Dev](mun-dev.md#construir-e-instalar)).

## Qué se ha comprobado y dónde

- **Los cambios de arriba** se comprobaron con las pruebas automáticas, y la
  mayoría en una consola virtual en un Mac con Apple Silicon.
- **Actualizar desde la v0.1.0-dev.5 y desde la v0.1.0-dev.6, y volver**, se
  ensayó en ese Mac con una imagen construida con este trabajo: MUN Collect y
  su Reef conservaron el progreso en los dos sentidos.
- **En MUN Dev** probamos cuatro imágenes de camino a esta versión, y ninguna
  es la propia versión.
  [Sus resultados](mun-dev.md#imágenes-de-camino-a-la-v010-dev61) dicen qué
  mostró cada una y qué no ha mostrado todavía ninguna placa.
- **Pendiente: los archivos de la propia versión.** Nada de esta página cuenta
  como comprobado con ellos, ni en Windows, Linux o macOS 15, hasta que el
  workflow Hosts se haya ejecutado con ellos; las notas de la versión dan su
  resultado ([compatibilidad](compatibility.md)).
