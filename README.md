# Brainrot-blox

Una página creada y diseñada tanto para los creadores como para los jugadores.

## Qué incluye

- Dados virtuales de 4, 6, 8, 10, 12 y 20 caras, dados de colores y perya.
- Lista de creadores en dos columnas con foto, enlace al directo y detección de **EN LIVE**.
- Jugadores con ID ligado a su IP e historial de tiradas.
- Pantalla **VERIFY** para consultar las tiradas de un ID o de un GAME ID.
- Cuentas con registro e inicio de sesión y panel de administración con la tecla **P**.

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
- En Render, define `VORTEX_PASSWORD` en las variables de entorno del servicio.
- El despliegue es automático al subir cambios a `main`; el servidor escucha en el puerto que Render asigna.
