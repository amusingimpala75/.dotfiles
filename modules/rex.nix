{
  inputs,
  ...
}:
{
  flake.modules.homeManager.rex-server =
    {
      osConfig,
      ...
    }:
    {
      imports = [ inputs.rex.homeManagerModules.default ];
      services.rex = {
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
