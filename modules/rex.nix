{
  inputs,
  self,
  ...
}:
{
  flake.homeModules.rex-nix =
    {
      config,
      lib,
      ...
    }:
    {
      options.programs.rex.extensions = lib.mkOption {
        default = [ ];
        type = lib.types.listOf (
          lib.types.submodule {
            options = {
              package = lib.mkOption {
                type = lib.types.path;
                description = "Lua entry-point file returning a module with a setup function.";
              };
              setup = lib.mkOption {
                default = { };
                type = lib.types.attrsOf lib.types.str;
              };
            };
          }
        );
      };

      config.programs.rex.config = lib.mkBefore (
        lib.concatMapStringsSep "\n" (
          ext:
          ''dofile("${ext.package}").setup{${
            lib.concatMapAttrsStringSep "\n" (k: v: "${k} = ${toString v},") ext.setup
          }}''
        ) config.programs.rex.extensions
      );
    };

  flake.modules.homeManager.rex-server =
    {
      config,
      lib,
      pkgs,
      osConfig,
      ...
    }:
    let
      leaf = inputs.leaf.packages.${pkgs.stdenv.hostPlatform.system}.default;
    in
    {
      imports = [
        inputs.rex.homeManagerModules.default
        self.homeModules.rex-nix
      ];

      home.packages = [ leaf ];

      programs.rex = {
        enable = true;
        extensions = [
          {
            package = "${pkgs.local.screensaver-rex}/share/screensaver-rex/init.lua";
            setup = {
              rex_cli = ''"${lib.getExe config.programs.rex.package}"'';
              saver = ''"matrix"'';
            };
          }
          {
            package = "${inputs.leaf}/lua/leaf/init.lua";
            setup = {
              bin = ''"${lib.getExe leaf}"'';
              path = ''(os.getenv("PATH") or "")'';
            };
          }
        ];
        package = inputs.rex.packages.${pkgs.stdenv.hostPlatform.system}.rex.overrideAttrs (old: {
          nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ pkgs.installShellFiles ];
          postInstall = (old.postInstall or "") + ''
            installShellCompletion --cmd rex \
              --bash <("$out/bin/rex" completion bash) \
              --fish <("$out/bin/rex" completion fish) \
              --zsh <("$out/bin/rex" completion zsh)
          '';
        });
      };

      services.rex = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
        enable = true;
        tailscale = {
          controlUrl = "https://headscale.amusingimpala.com";
          enable = true;
          hostname = osConfig.networking.hostName + "-rex";
        };
      };
    };

  flake-file.inputs = {
    leaf = {
      url = "github:DeepanshuMishraa/leaf";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    rex = {
      url = "https://pkgs.superlogical.com/rex/nix/stable.tar.gz";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };
}
