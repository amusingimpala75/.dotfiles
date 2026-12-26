{
  flake.modules.homeManager.tangled =
    {
      pkgs,
      ...
    }:
    {
      home.packages = [
        pkgs.unstable.tangled-cli
      ];
    };
}
