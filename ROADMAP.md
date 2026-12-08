# Roadmap

| Version | Milestone |
| --- | --- |
| 0.1.0 | Hardware discovery, CLI, security review and manual hardware validation |
| 0.2.0 | Universal StatusNotifierItem desktop applet and minimal secure Polkit integration |
| 0.3.0 | Live temperature and frequency monitoring |
| 0.4.0 | Optional preferences and startup configuration |
| 0.5.0 | Optional thermal protection |
| 0.6.0 | Optional AC and battery profiles |
| 1.0.0 | Stable release and Linux packaging |

The unprivileged applet will use D-Bus on Wayland and X11. Planned tray hosts include KDE Plasma’s native StatusNotifierItem support, GNOME with AppIndicator, Niri with Waybar or a compatible tray host, Hyprland with Waybar, Sway with a compatible tray host, and other StatusNotifierItem-compatible environments.

The applet will request Polkit authorization for operations exposed by a minimal privileged helper. The helper will validate the target Nouveau GPU and state and expose narrowly defined debugfs operations. Its API will accept neither filesystem paths nor commands.

Dynamic GPU load-based reclocking is outside the initial scope.
