# labwatch

> **Suite abierta multi-sala de monitoreo de pantallas, modo evaluación y Portal Web Docente HTTPS — construida como la Extensión #1 sobre [`linux-ad-gpo`](../linux-ad-gpo).**
>
> *English version: [README.md](README.md)*

## Qué ofrece

- **Aislamiento Multi-Sala (`Rooms`):** Administra salas de informática o salones de examen independientes, detectados automáticamente por Unidad Organizativa (OU) de Active Directory o prefijo de equipo.
- **Portal Web Docente HTTPS independiente (`:8443`):** Inicio de sesión directo contra Active Directory para docentes, sin entrar a Cockpit `:9090`, sin cuentas locales Linux ni `sudo`; TI conserva vista global.
- **Control de aula en tiempo real:** Miniaturas en vivo en RAM (`tmpfs`), modos `normal` / `exam` (lista blanca web + bloqueo USB/terminal) / `attention` (bloqueo a pantalla completa), silencio de audio, Wake-on-LAN y apagado remoto individual, por selección múltiple o por sala.
- **Diseño de extensión sin colisiones:** Construido estrictamente sobre el Contrato de Extensiones v1 de `linux-ad-gpo` (`extensions.d/`, tokens con alcance y hooks cliente `*.d/`).

## Estado actual

En desarrollo activo v2.0 — consulta [docs/PROJECT-STATUS.md](docs/PROJECT-STATUS.md) y [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Licencia

GNU General Public License v3.0 o posterior ([LICENSE](LICENSE)).
