# labwatch

[![Licencia: GPL v3](https://img.shields.io/badge/Licencia-GPLv3-blue.svg)](LICENSE)
[![Versión: v2.2.0](https://img.shields.io/badge/Versi%C3%B3n-v2.2.0-0066CC.svg)](#capacidades-principales-v220)
[![Extensión: linux-ad-gpo Contract v1](https://img.shields.io/badge/linux--ad--gpo-Contract%20v1.0-2ea44f.svg)](https://github.com/javobqcol/linux-ad-gpo/blob/main/docs/CONTRACT-V1.md)
[![Portal: HTTPS Independiente :8443](https://img.shields.io/badge/Portal%20Docente-HTTPS%20%3A8443-0066CC.svg)](#inicio-rápido-instalación)
[![Clientes: Multi-Distro Plasma 6](https://img.shields.io/badge/Clientes-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#despliegue-de-clientes-multi-distribución-kde-plasma-6)

> **Plataforma open-source de monitoreo multi-aula, control de exámenes/atención, control remoto interactivo noVNC y Portal Docente HTTPS independiente — construida como Extensión #1 sobre [`linux-ad-gpo`](https://github.com/javobqcol/linux-ad-gpo).**
>
> *English version: [README.md](README.md)*

---

## Capturas de pantalla

![Portal Docente LabWatch — Grilla de Aula](docs/screenshots/portal-grid.png)
*Portal Docente HTTPS `:8443` independiente: selector multi-aula, modos Normal / Examen / Atención, silencio por equipo, Wake-on-LAN y miniaturas en vivo (con foto de perfil AD en pantalla de bloqueo).*

![LabWatch — Control Remoto Interactivo bajo demanda (noVNC + krfb Wayland)](docs/screenshots/remote-control-novnc.png)
*Control remoto interactivo bajo demanda sobre HTTPS `:8443` (proxy WebSocket noVNC + `krfb` en Plasma 6 Wayland con compensación de escalado fraccional).*

---

## Arquitectura

```mermaid
flowchart LR
    subgraph CORE["Núcleo linux-ad-gpo (Contract v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS :636)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Equipos · Grupos · Inventario/MACs"]
    end

    subgraph LW["labwatch v2.1 (Extensión #1 — HTTPS Unificado :8443)"]
        SRV["labwatch-server<br/>Estado Multi-Aula · Pantallas tmpfs · Proxy WebSocket noVNC · WoL"]
        PORTAL["Portal Docente (/)<br/>Autenticación AD directa (Cero Cockpit / Cero sudo)"]
    end

    subgraph CLIENT["Estación KDE Plasma 6 (Arch · Fedora · Debian · openSUSE)"]
        AG["labwatch-heartbeat + labwatch-agent + krfb bajo demanda<br/>Hooks *.d/ (20-labwatch)"]
    end

    SRV -- "token extension:read" --> API
    PORTAL -- "Bind LDAPS directo (usuario@DOMINIO)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

---

## Capacidades principales (`v2.2.0`)

- **Aislamiento Multi-Aula (*Rooms*):** salas independientes asociadas automáticamente por OU de Active Directory (`match_type: "ou"`), prefijo de nombre (`match_type: "prefix"`) o respaldo `all`, cada una con su propio modo, lista blanca de URLs, silencio y control de energía.
- **Portal Docente HTTPS bilingüe (`:8443`, EN/ES):**
  - Autenticación directa contra Samba AD (`LDAPS :636`): los docentes **nunca** necesitan acceso a Cockpit (`:9090`), cuentas Linux locales ni `sudo`.
  - **Selector de grupos AD integrado:** configura `admin_groups`, `teacher_groups` y `allowed_groups` por aula directamente desde el portal sin editar archivos.
  - Grilla de **2 / 3 / 4 / 5 columnas**, selección múltiple por casillas y **Zoom HD (1 FPS)** que sube la resolución únicamente en la pantalla enfocada.
- **Control Remoto Interactivo bajo demanda (noVNC + Wayland `krfb`):**
  - Cliente noVNC embebido sobre el mismo puerto HTTPS `:8443` mediante proxy WebSocket RFC 6455 en Python puro (sin abrir puertos extra en el servidor).
  - Arranca `krfb` en la sesión Plasma 6 Wayland del estudiante solo bajo demanda (contraseña VNC efímera de un solo uso, compensación automática de escalado fraccional `display_scale`, apagado automático por inactividad y regla `firewalld` limitada a la IP del servidor LabWatch).
- **Control en tiempo real del aula:**
  - Miniaturas en vivo almacenadas en RAM (`tmpfs`, 64 MB, cero desgaste de SSD) + estado en línea en pantalla de login SDDM.
  - Tres modos por aula o por equipo individual: `normal`, `exam` (lista blanca editable de URLs + bloqueo USB y terminal) y `attention` (bloqueo a pantalla completa con mensaje del docente).
  - **Silencio de altavoces global o por equipo individual** (`wpctl`/`pactl`), Wake-on-LAN (con MACs del inventario de `linux-ad-gpo`) y apagado remoto individual, por lote o por aula con reconfirmación de clave AD.
- **Integración limpia Contract v1:**
  - Registra `extensions.d/labwatch.json` con 3 **plantillas escolares para `gpo-wizard`** y el hook **`client_deploy`** (una sola casilla dentro de Cockpit *Despliegue de Clientes*).
  - Usa estrictamente los hooks `*.d/` del cliente (`20-labwatch.*`), conserva el cierre limpio de Plasma 6 (`PartOf` solo en `.timer`) e incluye desinstaladores completos de servidor y cliente (`man labwatch(8)`).

> **Requisito de escritorio:** `labwatch-agent` está diseñado para estaciones **KDE Plasma 6** (Wayland `spectacle` + `krfb` + XDG Kiosk). El núcleo `linux-ad-gpo` soporta tanto KDE Plasma 6 como GNOME.

---

## Inicio rápido: instalación

Requiere un servidor `linux-ad-gpo` activo (Debian 13 + Samba 4 AD DC). En el Controlador de Dominio, ejecuta **1 solo comando**:

```bash
sudo linux-ad-gpo-ext install https://github.com/javobqcol/labwatch.git
```

*(O clona manualmente el repositorio y corre `sudo ./server/install.sh`.)*

Qué configura `server/install.sh` automáticamente:
1. Lee `/etc/linux-ad-gpo/server.conf` y crea un token acotado `extension:read` con `linux-ad-gpo-token`.
2. Firma el certificado HTTPS `:8443` con la CA del dominio (`/etc/linux-ad-gpo/pki/ca.pem`).
3. Instala `novnc`, monta el `tmpfs` de 64 MB en `/run/labwatch/screens`, inicia `labwatch-server.service`, instala `man labwatch(8)` y registra `/etc/linux-ad-gpo/extensions.d/labwatch.json`.

### Despliegue de clientes (multi-distribución KDE Plasma 6)

- **Desde Cockpit (recomendado):** abre **Cockpit (`:9090`) → Despliegue de Clientes**, selecciona los equipos, marca **Instalar cliente LabWatch** y pulsa **Ejecutar despliegue**.
- **Desde consola:**
  ```bash
  sudo /opt/labwatch/client/deploy.sh --host 10.0.10.50,10.0.10.51 --ssh-user linux-ad-gpo-deploy
  ```

### Desinstalación limpia (sin tocar el núcleo `linux-ad-gpo`)

```bash
# Quitar agente y los 5 hooks *.d/ de labwatch en las estaciones
sudo /opt/labwatch/client/deploy.sh --host 10.0.10.50,10.0.10.51 --ssh-user linux-ad-gpo-deploy --uninstall

# Quitar el servidor vía Contract v1 (añade --purge para borrar /etc/labwatch y /var/lib/labwatch)
sudo linux-ad-gpo-ext uninstall labwatch --yes
```

---

## Guía de diseño Multi-Aula (buenas prácticas para colegios)

No crees OUs con nombres de docentes (`OU=Profesor1`): los docentes cambian de sala o cursos cada año. Separa **estructura física (OUs)** de **permisos (Grupos de seguridad AD)**:

```text
OU=Workstations                ← GPOs comunes a todas las salas (Flatpaks, navegador, reposo)
 ├── OU=Sala-1                 ← PCs físicos de Sala 1 (y su impresora CUPS si tiene)
 ├── OU=Sala-2                 ← PCs físicos de Sala 2
 └── OU=Sala-3                 ← PCs físicos de Sala 3

OU=Users
 ├── OU=Docentes               ← Docentes (sin restricciones Kiosk de estudiantes)
 └── OU=Estudiantes            ← GPO común de estudiantes (Kiosk, USB, navegador)
```

### Cómo garantizar que cada docente vea y controle solo su(s) sala(s)
1. **Crea grupos de seguridad en AD** por salón físico (`docentes-sala1`, `docentes-sala2`, …) y mete a cada docente únicamente en los grupos de las salas donde dicta clase — **no** metas a docentes comunes en `Domain Admins` (los administradores siempre ven todas las salas).
2. **En LabWatch (`https://<IP-DC>:8443`) → Gestionar Aulas (como Admin):**
   - Crea `Sala 1` (`Coincidencia: OU de AD` → `OU=Sala-1,OU=Workstations`, `Grupos autorizados`: `docentes-sala1`).
   - Repite para `Sala 2`, `Sala 3`, etc. *(Cualquier miembro de `allowed_groups` de un aula puede iniciar sesión como docente automáticamente.)*
3. **Elimina o restringe el aula por defecto `All Workstations`** (cualquier aula con `Grupos autorizados` vacío es visible para todos los docentes).

El servidor aplica el aislamiento en cada endpoint (`403 Forbidden` para miniaturas, modos Atención/Examen, apagado o noVNC fuera de las salas autorizadas). Si dos docentes comparten la Sala 2 (jornada mañana/tarde), ambos van a `docentes-sala2`. El año siguiente, reasignar una sala toma 5 segundos cambiando un grupo.

---

## Documentación y pruebas

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Arquitectura y hooks Contract v1
- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Avance de hitos y comandos de verificación
- [docs/BACKLOG.md](docs/BACKLOG.md) — Hoja de ruta `v2.2` (aviso de toma de control remoto, abrir URL / mensaje instantáneo al aula, pausa de impresión en examen)
- Página manual en el servidor: `man labwatch(8)`

```bash
# Ejecutar pruebas unitarias y de integración
python3 -m unittest discover -s tests -v
```

## Licencia

GNU General Public License v3.0 o posterior ([LICENSE](LICENSE)).
