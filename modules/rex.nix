{
  inputs,
  ...
}:
{
  flake.modules.homeManager.rex-server =
    {
      lib,
      pkgs,
      osConfig,
      ...
    }:
    {
      imports = [ inputs.rex.homeManagerModules.default ];

      programs.rex = {
        enable = true;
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

  flake-file.inputs.rex = {
    url = "https://pkgs.superlogical.com/rex/nix/stable.tar.gz";
    inputs.nixpkgs.follows = "nixpkgs";
  };
}
