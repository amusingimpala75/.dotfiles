{
  flake.modules.homeManager.ladybird =
    {
      pkgs,
      ...
    }:
    {
      home.packages = [ pkgs.unstable.ladybird ];
    };
}
