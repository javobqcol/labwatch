# labwatch

[![Licencia: GPL v3](https://img.shields.io/badge/Licencia-GPLv3-blue.svg)](LICENSE)
[![Extensión: linux-ad-gpo Contrato v1](https://img.shields.io/badge/linux--ad--gpo-Contrato%20v1.0-2ea44f.svg)](https://github.com/javobqcol/linux-ad-gpo/blob/main/docs/CONTRACT-V1.md)
[![Portal: HTTPS Independiente :8443](https://img.shields.io/badge/Portal%20Docente-HTTPS%20%3A8443-0066CC.svg)](#instalación-rápida-del-servidor)
[![Clientes: Multi-Distro Plasma 6](https://img.shields.io/badge/Clientes-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#despliegue-de-clientes-multi-distro)

> **Suite abierta multi-sala de monitoreo en vivo, control de evaluación y Portal Web Docente HTTPS independiente — construida como la Extensión #1 sobre [`linux-ad-gpo`](https://github.com/javobqcol/linux-ad-gpo).**
>
> *English version: [README.md](README.md)*

---

## Arquitectura

```mermaid
flowchart LR
    subgraph CORE["Núcleo linux-ad-gpo (Contrato v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS :636)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Equipos · Inventario/MACs"]
    end

    subgraph LW["labwatch (Extensión #1 — HTTPS Unificado :8443)"]
        SRV["labwatch-server<br/>Estado Multi-Sala · Capturas tmpfs · WoL · Apagado"]
        PORTAL["Portal Docente (/)<br/>Login AD directo (cero Cockpit / cero sudo)"]
    end

    subgraph CLIENT["Estación KDE Plasma 6 (Arch · Fedora · Debian · openSUSE)"]
        AG["labwatch-heartbeat + labwatch-agent<br/>Se acopla vía hooks *.d/ (20-labwatch)"]
    end

    SRV -- "token extension:read" --> API
    PORTAL -- "Bind LDAPS directo (usuario@DOMINIO)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

## Capacidades principales

- **Aislamiento Multi-Sala (`Rooms`):** Salas de informática y salones de examen independientes agrupados automáticamente por Unidad Organizativa de AD (`match_type: "ou"`), prefijo de equipo (`match_type: "prefix"`) o `all`, cada uno con modo, lista blanca, silencio y energía aislados.
- **Portal Web Docente HTTPS bilingüe (`:8443`, EN/ES):**
  - Autenticación directa contra Samba AD (`LDAPS :636`) — cero Cockpit `:9090`, cero cuentas Linux locales y cero `sudo` para docentes.
  - Aislamiento por roles: TI (`Domain Admins` / `labwatch-admins`) gestiona todos los salones; los docentes solo ven sus salas asignadas (`allowed_groups`).
  - Selector de **`2 | 3 | 4 | 5` columnas**, **selección múltiple con checkbox** para acciones en lote, botones circulares con iconos SVG y **Zoom HD (1 FPS)** bajo demanda que sube resolución y refresco solo en la pantalla ampliada.
- **Control de aula en tiempo real:**
  - Miniaturas Wayland/KDE en RAM (`tmpfs`, 64 MB, sin desgaste de SSD) + estado en vivo incluso en pantalla de inicio SDDM.
  - Tres modos por sala o por equipo: `normal`, `exam` (lista blanca web editable + bloqueo USB y terminal) y `attention` (bloqueo a pantalla completa con mensaje del docente).
  - Silencio de parlantes (`wpctl`), Wake-on-LAN (usando MACs del inventario central de `linux-ad-gpo`) y apagado remoto individual, en lote o por sala con re-verificación de contraseña AD.
- **Integración cliente sin colisiones:** Se integra exclusivamente mediante los hooks `*.d/` de `linux-ad-gpo` (`xdg-layers.d/20-labwatch.conf`, Chrome/Chromium/Brave/Edge/Firefox `20-labwatch.json`, `guards/$USER/konsole.labwatch`, `20-labwatch-usb.rules`, `inventory.d/labwatch.json`) y preserva el cierre limpio de Plasma 6 (`PartOf` solo en `.timer`).

---

## Instalación rápida del servidor

Requiere un servidor `linux-ad-gpo` activo (Debian 13 + Samba 4 AD DC). Ejecuta en el Controlador de Dominio:

```bash
git clone https://github.com/javobqcol/labwatch.git
cd labwatch
sudo ./server/install.sh
```

El instalador automatiza:
1. Lee `/etc/linux-ad-gpo/server.conf` y crea un token `extension:read` con `linux-ad-gpo-token`.
2. Firma el certificado HTTPS `:8443` con la CA del dominio (`/etc/linux-ad-gpo/pki/ca.pem`).
3. Registra `/etc/linux-ad-gpo/extensions.d/labwatch.json` para aparecer automáticamente en Cockpit → **Linux GPO Policies → Extensiones Registradas**.
4. Monta `tmpfs` de 64 MB en RAM en `/run/labwatch/screens` y arranca `labwatch-server.service`.

### Dominio nuevo vs. Dominio AD existente (Preset Escolar)

- **Dominio que ya tiene GPOs:** `apply-classroom-preset.sh` detecta las políticas existentes y **se salta automáticamente** sin tocar tus OUs, grupos ni GPOs. Solo mapea tus OUs/prefijos en **Gestionar Salones** en `https://<IP-DC>:8443`.
- **Dominio limpio (0 GPOs):** Pregunta `[y/N]` si deseas cargar 3 políticas escolares listas para aula (`labwatch-classroom-workstations`, `labwatch-students-desktop`, `labwatch-teachers-desktop`) y los grupos `Teachers`/`Students` sin configuración manual. Reversible en cualquier momento con:
  ```bash
  sudo /opt/labwatch/server/scripts/apply-classroom-preset.sh --clean
  ```

---

## Despliegue de clientes (Multi-Distro)

Probado en vivo en **Arch Linux**, **Fedora KDE (SELinux Enforcing)**, **Debian 13 KDE** y **openSUSE Tumbleweed** (con el cliente de `linux-ad-gpo` previamente desplegado):

```bash
cp client/client.conf.example client/client.conf
# Edita SERVER_IP y SERVER_URL (https://dc01.<dominio>:8443)

./client/deploy.sh --fetch-creds
./client/deploy.sh --host WKST-01,WKST-02 --ssh-user sysadmin
```

Abre **`https://<IP-DC>:8443`** e inicia sesión con cualquier cuenta AD en `Domain Admins` o `Teachers` (`TEACHER_GROUPS`).

---

## Documentación y pruebas

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Arquitectura de la extensión y contrato de hooks
- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Progreso por hitos y comandos de verificación
- Ejecutar pruebas locales: `python3 -m unittest discover -s tests -v`

## Licencia

GNU General Public License v3.0 o posterior ([LICENSE](LICENSE)).
