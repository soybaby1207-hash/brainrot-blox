# BRAINROT BLOX

Página de dados virtuales BRAINROT BLOX con login real, panel de administración (tecla **P**), lista de creadores en dos columnas y detección de directos en vivo.

## Contenido

| Archivo | Qué es |
|---|---|
| `brainrot.html` | Página completa (HTML/CSS/JS, sonidos y fondos incrustados). |
| `server.py` | Servidor HTTP + API JSON con SQLite (solo librería estándar de Python 3.10+). |
| `server.bat` | Lanzador para Windows: arranca el servidor en `http://127.0.0.1:8080`. |

## Arranque rápido

1. Instala Python 3.10 o superior.
2. Ejecuta `server.bat` (o `python server.py`).
3. Abre `http://127.0.0.1:8080`.

El servidor sirve `brainrot.html` y crea `brainrot.db` a su lado la primera vez.

## Cuenta de administrador

- Usuario: `byvortex2k`
- Contraseña por defecto: `wbabyklk`

Cámbiala definiendo la variable de entorno `VORTEX_PASSWORD` antes de arrancar (en producción usa siempre otra contraseña):

```bat
set VORTEX_PASSWORD=tu_clave_segura
python server.py
```

Solo una sesión con `isAdmin: true` puede añadir/borrar creadores y abrir el panel con la tecla **P**. Un usuario normal o invitado que pulse **P** no ve nada.

## Creadores

- Dos columnas independientes: izquierda (`col = 0`) y derecha (`col = 1`). Cada formulario añade solo a su columna.
- Cada creador lleva:
  - **Nombre** (lo único visible en la fila, centrado).
  - **Link del directo** obligatorio (TikTok `/live`, Twitch, Kick o YouTube en directo).
  - **Link del perfil** opcional; al pulsar el nombre se abre el directo si está en vivo y el perfil si no lo está.
  - **Foto** opcional (se recorta a 128×128 JPEG en el navegador).
- La insignia **EN LIVE** y el aro estático aparecen cuando el servidor detecta que el creador está transmitiendo (consulta TikTok, Kick y Twitch; caché de 25 s, refresco de la página cada 30 s).
- No se permiten duplicados dentro de la misma columna (misma plataforma + canal).

## API

Todas las respuestas son JSON. Autenticación por `Authorization: Bearer <token>`.

| Método | Ruta | Acceso | Descripción |
|---|---|---|---|
| `GET` | `/health` | público | Estado del servidor. |
| `POST` | `/api/signup` | público | Crear cuenta normal `{username, email, password}`. |
| `POST` | `/api/login` | público | Entrar `{username|email, password}` → `{token, user}`. |
| `POST` | `/api/logout` | sesión | Cerrar sesión. |
| `GET` | `/api/me` | sesión | Usuario actual. |
| `GET` | `/api/creators` | público | Lista de creadores con `live`, `col`, `photo`, `profile`. |
| `POST` | `/api/creators` | admin | Añadir creador `{name, url, profile?, photo?, col}`. |
| `DELETE` | `/api/creators/<id>` | admin | Borrar creador. |
| `GET` | `/api/users` | admin | Lista de usuarios registrados. |

## Variables de entorno

| Variable | Por defecto | Uso |
|---|---|---|
| `BRAINROT_HOST` | `0.0.0.0` | Interfaz de escucha. |
| `BRAINROT_PORT` | `8080` | Puerto. |
| `BRAINROT_PAGE` | `brainrot.html` (o la copia de Downloads si no existe) | Ruta al HTML servido. |
| `BRAINROT_DB` | `brainrot.db` | Ruta a la base de datos SQLite. |
| `VORTEX_PASSWORD` | `wbabyklk` | Contraseña del administrador. |
| `BRAINROT_CORS` | `*` | Origen permitido para CORS. |

## Notas de despliegue

- `brainrot.db`, `server.log`, `server.err` y `server.pid` están en `.gitignore`; no subas la base de datos ni logs.
- Para exponerlo temporalmente puedes usar un túnel (por ejemplo `cloudflared tunnel --url http://127.0.0.1:8080`) o desplegar `server.py` en cualquier VPS con Python 3.
- La detección de directos depende de que TikTok/Twitch/Kick respondan al servidor; si fallan, el creador se muestra como no live y el nombre enlaza a su perfil.
