# Brainrot-blox

Una página creada y diseñada tanto para los creadores como para los jugadores.

## Qué incluye

- Dados virtuales de 4, 6, 8, 10, 12 y 20 caras, dados de colores y perya.
- Lista de creadores en dos columnas con foto, enlace al directo y detección de **EN LIVE**.
- Jugadores con ID ligado a su IP e historial de tiradas.
- Pantalla **VERIFY** para consultar las tiradas de un ID o de un GAME ID.
- Cuentas con registro e inicio de sesión y panel de administración con la tecla **P**.
- Visitantes sin login visibles en el panel con su IP; el admin puede enviarles preguntas o pedirles que inicien sesión.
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

- `bridge.bat` (fuera de este repo) levanta el bridge local en `http://127.0.0.1:7799`.
- En Chrome, una página pública HTTPS (Render) no puede hacer ping/fetch a `127.0.0.1` (bloqueo Local Network Access del espacio `loopback`). El Teleport lo resuelve abriendo una pestaña de navegación a `http://127.0.0.1:7799/launch?...&handoff=1`: la pestaña lanza Roblox, avisa al opener con `postMessage` y se cierra.
- Si el navegador bloquea la pestaña (teleport automático tras una tirada, sin gesto reciente), el Teleport navega en la misma pestaña al bridge y la página del bridge vuelve atrás sola.
- En Edge y en páginas servidas por el propio bridge (`http://127.0.0.1:7799/`), el ping y el lanzamiento directo siguen usándose sin cambios.
