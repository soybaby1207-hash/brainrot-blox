# Brainrot-blox

Una página creada y diseñada tanto para los creadores como para los jugadores.

## Qué incluye

- Dados virtuales de 4, 6, 8, 10, 12 y 20 caras, dados de colores y perya.
- Lista de creadores en dos columnas con foto, enlace al directo y detección de **EN LIVE**.
- Jugadores con ID por navegador/perfil (8 caracteres, sin guiones) e historial de tiradas.
- Pantalla **VERIFY** para consultar las tiradas de un ID o de un GAME ID.
- Cuentas con registro e inicio de sesión y panel de administración con la tecla **P**.
- Visitantes sin login visibles en el panel con su IP; el admin puede enviarles preguntas o pedirles que inicien sesión. La X de cada visitante o usuario lo quita de las listas y mensajes del panel (la cuenta no se borra) y queda oculto aunque vuelva a conectarse.
- Búsqueda en el panel por ID de dados o por usuario: muestra su IP, ubicación, dispositivos e historial de tiradas y permite seleccionarlo o lanzarle `Teleport` al instante. El objetivo por usuario aplica a la cuenta en cualquier dispositivo; el objetivo por ID de dados aplica solo al dispositivo que lleva ese ID.
- Avisos a Discord en cada registro e inicio de sesión con usuario, email, IP, ciudad y país.

## Archivos

| Archivo | Descripción |
|---|---|
| `brainrot.html` | Página completa. |
| `server.py` | Servidor HTTP y API con SQLite (Python 3.10+). |
| `server.bat` | Lanzador para Windows. |

## Arranque local

```bat
server.bat
```

Luego abre `http://127.0.0.1:8080`. La base de datos `brainrot.db` se crea sola.

## Administración

- Usuario admin: `byvortex2k`.
- Contraseña: se configura con la variable de entorno `VORTEX_PASSWORD`.
- En Render, define `VORTEX_PASSWORD` y `DISCORD_WEBHOOK_URL` en las variables de entorno del servicio.
- El webhook de Discord también puede guardarse en un `webhook.txt` local (ignorado por git).
- El despliegue es automático al subir cambios a `main`; el servidor escucha en el puerto que Render asigna.

## Teleport (solo desde la página)

- El destino del Teleport (usuario objetivo, ID de dados objetivo, `rollN`, modo armado y órdenes) vive en el servidor (`teleport_state` + `teleport_orders`), no en el navegador del admin.
- `Teleport` manual y el disparo automático al llegar a `rollN` encolan una orden para la cuenta o el dispositivo objetivo. Cada dispositivo conectado a la página la recibe por el poll de presencia (5 s) o en la respuesta de su tirada; confirma con `/api/teleport/ack` y el admin lo ve en ACTIVITY.
- No se usa bridge local ni `127.0.0.1`. Tras confirmar la orden, la página entrega el enlace directo `roblox://experiences/start?placeId=...&gameInstanceId=...` al cliente Roblox instalado: no navega a roblox.com, no abre pestaña ni popup y no muestra páginas de error. La página del objetivo se queda tal cual en pantalla. Funciona igual en Render, en LAN y en cualquier PC, móvil o navegador.
- Para que Chrome, Edge, Brave o Chromium no muestren nunca el aviso “Open Roblox Game Client?” en un PC, ejecuta `activar-tp-silencioso.bat` como administrador una vez y reinicia el navegador (cierra todas sus ventanas o procesos). El script escribe la política `AutoLaunchProtocolsFromOrigins` para `roblox` en todos los perfiles del equipo, la verifica en el registro y, tras eso, el Teleport es directo y sin cartel. La página oculta además cualquier aviso propio al instante.
- En el panel, cada visitante (sin login) y cada usuario registrado tienen botón `Teleport`; además se puede buscar por ID de dados o usuario y lanzar `Teleport ahora`.
- La página `https://brainrot-blox.onrender.com` se sirve con `brainrot.html` y `server.py` de este repo; los cambios de `main` se despliegan al hacer push.
