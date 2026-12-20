-- À ajouter dans ~/.config/hypr/hyprland.lua (pour utilisateurs hyprland-lua)
-- Dans votre bloc hl.on("hyprland.start", function () ... end) :
hl.exec_cmd("~/.local/bin/agentic wallpaper start")

-- Raccourcis (en supposant local mainMod = "SUPER") :
hl.bind(mainMod .. " + A", hl.dsp.exec_cmd("~/.local/bin/agentic panel"))
hl.bind(mainMod .. " + SHIFT + A", hl.dsp.exec_cmd("~/.local/bin/agentic wallpaper toggle"))
