# Glosario

[English](../glossary.md) · **Español**

Términos que usan la documentación y el código de MUN™.

| Término | Significado |
| --- | --- |
| BOP | Buy. Own. Play. (Compra. Posee. Juega.) Una copia legítima de un juego basta para poseerlo y jugarlo sin conexión; las cuentas son opcionales |
| MUN | La consola y el proyecto |
| MUN Dev | El perfil experimental de desarrollo de MUN OS para la Radxa Dragon Q6A, la placa sobre la que se hace MUN ([MUN Dev](mun-dev.md)). No es la consola montada |
| MUN OS | El sistema operativo de la consola. Por ahora solo existen imágenes de desarrollo: una para QEMU y otra que construyes tú para MUN Dev |
| MUN Shell | La interfaz de la consola, `mun-shell` |
| Tarjeta | Medio que guarda una imagen de juego escrita entera: el juego, su presentación y sus partidas ([game-cards.md](../game-cards.md), en inglés). En el laboratorio, una imagen ext4 en bruto que se conecta en caliente a un invitado de QEMU |
| Paquete del juego | Experimental, desde la v0.1.0-dev.6: el archivo que distribuye un estudio, `NOMBRE.mun`, la imagen de juego que la biblioteca lee en la consola o en `MUN/` de una microSD; `NOMBRE.mundisk` se sigue leyendo ([library.md](../library.md), en inglés) |
| Universe (Universo) | En el arco de la pantalla principal, la sección de lo que rodea a MUN más allá de los juegos de la consola, en construcción: Tienda, Catálogo, Crear y Comunidad; todavía no se puede abrir nada en ella. En la v0.1.0-dev.5 y anteriores, la entrada de la pantalla principal para lo que la consola tenía a mano: el juego de la tarjeta que había en la ranura |
| Games (Juegos) | En el arco de la pantalla principal, la sección que muestra el juego de la tarjeta que hay en la ranura y los juegos de la biblioteca |
| Biblioteca | Experimental, desde la v0.1.0-dev.6: juegos guardados como archivos, en la consola o en `MUN/` de una microSD, cada uno identificado por su título y su edición ([library.md](../library.md), en inglés). Sus partidas viven en la consola, a diferencia de las de una tarjeta entera |
| Manifiesto | El descriptor de la tarjeta, en su raíz: `mun.toml` (o `neptune.toml` en una tarjeta anterior); se valida como entrada no fiable |
| Generación de nombres | Las tarjetas anteriores llevan `neptune.toml` y guardan como `neptune-save/1`; las actuales, `mun.toml` y `mun-save/1`. La consola lee las dos y escribe en cada tarjeta la suya ([game-cards.md](../game-cards.md#naming-generations), en inglés) |
| Inserción | Una inserción de una tarjeta, identificada por un valor aleatorio que crea el servicio de tarjetas; cada sesión está ligada a una |
| Tarjeta activa | La única tarjeta que la consola usa a la vez, la primera que se insertó; una segunda espera |
| Retirada segura | Liberar una tarjeta antes de sacarla: ninguna sesión la usa, las escrituras han terminado y se desmonta de forma estricta (en la consola, *Retirar con seguridad*) |
| Sesión | Una ejecución de un juego desde una tarjeta, supervisada por el lanzador, con un resultado |
| Perfil de ejecución | Lo que un juego puede usar y debe aportar: `linux-arm64-v0` (framebuffer), `linux-arm64-gl-v0` (DRM, OpenGL, audio) o, en beta, `linux-arm64-wayland-v0` (Vulkan en una ventana de Wayland, audio) ([runtime.md](../runtime.md), en inglés) |
| Compositor | Lo que pone en la pantalla la ventana de un juego de `linux-arm64-wayland-v0`; hay uno por sesión ([runtime.md](../runtime.md#compositor), en inglés) |
| Envoltorio de la partida | El archivo JSON que la consola escribe en la tarjeta alrededor de la partida de un juego ([saves.md](../saves.md), en inglés) |
| Partida de directorio | Una partida que la consola hace con los archivos que el propio juego escribe, declarados como unidades en el manifiesto |
| Unidad de partida / punto de guardado | Una unidad es un archivo que la tarjeta declara completo por sí mismo, con una comprobación de que lo está; un punto de guardado es un instante que la consola puede verificar (el juego congelado, ninguna unidad abierta para escribir, todas completas), el único en que copia unidades a la tarjeta |
| Laboratorio | El entorno de desarrollo, pruebas e inyección de fallos con QEMU, en `vm/`; no es una plataforma de producto |
| Constructor (builder) | Una VM de QEMU desechable que construye una imagen de MUN OS y se borra después |
| Invitado de imagen | Un invitado de QEMU que arranca desde una build de desarrollo, sin interfaz de red |
| BUILD-INFO | El registro, legible por máquina, de una build: fuentes, paquetes, herramientas de compilación, configuración y huellas ([os/README.md](../../os/README.md), en inglés) |

## Las palabras de la consola

Esta sección solo está en la versión española. La consola pregunta el idioma
en su primer arranque, y después se cambia en *Settings* › *Language and
time* › *Language*. En español, los menús muestran estas etiquetas; la
documentación en español usa las de la columna derecha.

| En inglés | En español |
| --- | --- |
| Card | Tarjeta |
| Games / Home | Juegos / Inicio |
| Universe | Universo |
| Settings | Configuración |
| Power off / Restart | Apagar / Reiniciar |
| Play / Continue | Jugar / Continuar |
| Eject safely | Retirar con seguridad |
| Ejecting… | Retirando… |
| You can remove the card | Puedes retirar la tarjeta |
| Card not valid | Tarjeta no válida |
| Session ended | Sesión terminada |
| OK | Aceptar |
| Select / Back | Elegir / Atrás |
| Offline | Sin conexión |
| Display / Sound | Pantalla / Sonido |
| Controllers / Storage | Mandos / Almacenamiento |
| Appearance / Reduce motion | Apariencia / Reducir movimiento |
| Language and time / Language | Idioma y hora / Idioma |
| Time format / Set time | Formato de hora / Ajuste de hora |
| Resolution | Resolución |
| System sounds | Sonidos del sistema |
| Auto power off | Apagado automático |
| Network / System | Red / Sistema |
| Reset settings | Restablecer ajustes |
| Reset console | Restablecer la consola |

## Lo que no se traduce

Las órdenes y sus opciones (`./mun play --card collect`), las rutas y los
nombres de archivo (`.local/gamecards/`), los campos de JSON y TOML, los
códigos de error, los identificadores y los nombres de producto (MUN, MUN OS,
MUN Shell, MUN Collect). Lo que imprime una herramienta se cita en el idioma
en que lo imprime: los mensajes de `mun-card` (`./mun card`) están en
español y su ayuda (`--help`) en inglés; `./mun get`, `./mun play`,
`./mun dev` y QEMU, en inglés.
