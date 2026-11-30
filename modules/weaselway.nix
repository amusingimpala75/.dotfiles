{
  inputs,
  ...
}:
{
  flake.modules.nixos.weaselway =
    {
      pkgs,
      ...
    }:
    {
      imports = [ inputs.weaselway.nixosModules.weaselway ];

      weaselway = {
        enable = true;
        session = "custom";
      };

      environment.systemPackages = [
        (pkgs.writeShellApplication {
          name = "custom-weaselway-session";
          text = ''
            export XDG_CURRENT_DESKTOP=niri
            exec niri --session "$@"
          '';
          runtimeInputs = [
            (pkgs.custom-niri.wrap {
              settings.debug.render-drm-device = "/dev/dri/by-path/platform-dxgdrm-render";
            })
          ];
        })
      ];
    };

  flake-file.inputs.weaselway.url = "github:weaselway/weaselway";
}
