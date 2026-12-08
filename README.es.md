# labwatch

[![Licencia: GPL v3](https://img.shields.io/badge/Licencia-GPLv3-blue.svg)](LICENSE)
[![Extensión: linux-ad-gpo Contrato v1](https://img.shields.io/badge/linux--ad--gpo-Contrato%20v1.0-2ea44f.svg)](../linux-ad-gpo/docs/CONTRACT-V1.md)
[![Portal: HTTPS Independiente :8443](https://img.shields.io/badge/Portal%20Docente-HTTPS%20%3A8443-0066CC.svg)](#capacidades-principales)
[![Clientes: Multi-Distro Plasma 6](https://img.shields.io/badge/Clientes-Arch%20%7C%20Fedora%20%7C%20Debian%20%7C%20openSUSE-1793D1.svg)](#capacidades-principales)

> **Suite abierta multi-sala de monitoreo en vivo, control de evaluación y Portal Web Docente HTTPS independiente — construida como la Extensión #1 sobre [`linux-ad-gpo`](../linux-ad-gpo).**
>
> *English version: [README.md](README.md)*

---

## Arquitectura

```mermaid
flowchart LR
    subgraph CORE["Núcleo linux-ad-gpo (Contrato v1)"]
        AD["Samba 4 AD DC<br/>(LDAPS / StartTLS)"]
        API["linux-ad-gpo-api (:8760)<br/>OUs · Equipos · Inventario/MACs"]
    end

    subgraph LW["labwatch (Extensión #1 — HTTPS Unificado :8443)"]
        SRV["labwatch-server<br/>Estado Multi-Sala · Capturas tmpfs · WoL · Apagado"]
        PORTAL["Portal Docente (/)<br/>Login AD directo (cero Cockpit / cero sudo)"]
    end

    subgraph CLIENT["Estación KDE Plasma 6"]
        AG["labwatch-agent + heartbeat<br/>Se acopla vía hooks *.d/ (20-labwatch)"]
    end

    SRV -- "token extension:read" --> API
    PORTAL -- "Bind LDAP directo (usuario@DOMINIO)" --> AD
    AG -- "HTTPS :8443 (/api/v1/*)" --> SRV
```

## Capacidades principales

- **Aislamiento Multi-Sala (`Rooms`):** Salas de informática y salones de examen independientes descubiertos automáticamente por Unidad Organizativa de AD (`match_type: "ou"`) o prefijo de equipo (`match_type: "prefix"`), cada uno con modo, lista blanca, silencio y energía aislados.
- **Portal Web Docente HTTPS independiente (`:8443`):** Autenticación directa contra Active Directory sin entrar a Cockpit `:9090`, sin cuentas Linux locales ni `sudo`; TI (`Domain Admins`) conserva vista global de todas las salas.
- **Control de aula en tiempo real:**
  - Miniaturas en vivo almacenadas en RAM (`tmpfs`, protegiendo el SSD) + latido de estado en pantalla de login SDDM.
  - Tres modos por sala o por equipo: `normal`, `exam` (lista blanca web editable + bloqueo USB y terminal) y `attention` (bloqueo a pantalla completa con regla KWin).
  - Silencio de parlantes (`wpctl`), Wake-on-LAN (usando MACs del inventario de `linux-ad-gpo`) y apagado remoto individual, por selección múltiple o por sala con re-verificación de contraseña AD.
- **Integración cliente sin colisiones:** Se integra exclusivamente mediante los hooks `*.d/` de `linux-ad-gpo` (`xdg-layers.d/20-labwatch.conf`, Chrome/Firefox `20-labwatch.json`, `guards/$USER/konsole.labwatch`, `20-labwatch-usb.rules`, `inventory.d/labwatch.json`) y preserva el cierre limpio de Plasma 6 (`PartOf` solo en `.timer`, nunca en `.service`).

## Estado y documentación

- [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) — Progreso actual por hito
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Arquitectura de la extensión y contrato de hooks

## Licencia

GNU General Public License v3.0 o posterior ([LICENSE](LICENSE)).
