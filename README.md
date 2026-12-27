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

## Teleport y bridge local

- `bridge.bat` (fuera de este repo) levanta el bridge local en `http://127.0.0.1:7799`. Sirve la misma página `brainrot.html` y hace de proxy para `/api/*` hacia el servidor local (`127.0.0.1:8080`) o, si no está, hacia `https://brainrot-blox.onrender.com`.
- El destino del Teleport (usuario objetivo, ID de dados objetivo, `rollN`, modo armado y órdenes) vive en el servidor (`teleport_state` + `teleport_orders`), no en el navegador del admin.
- `Teleport` manual y el disparo automático al llegar a `rollN` encolan una orden para la cuenta objetivo. Cada dispositivo con esa cuenta iniciada la recibe por el poll de presencia (5 s) o en la respuesta de su tirada y lanza Roblox en su propio bridge local; después confirma con `/api/teleport/ack` y el admin lo ve en ACTIVITY.
- En una página pública HTTPS (Render) Chrome bloquea `fetch`/imagen a `127.0.0.1:7799` por Local Network Access. El dispositivo objetivo confirma la orden y navega en la misma pestaña a `http://127.0.0.1:7799/launch?...&handoff=1`: el bridge lanza Roblox y responde `204 No Content`, y Chrome mantiene la página actual en pantalla sin parpadeo — sin pestaña nueva ni popup.
- Abrir la página desde el bridge (`http://127.0.0.1:7799/`, lo que hace `bridge.bat`) evita el bloqueo en todos los navegadores y lanza directo por `fetch`.
