{
  perSystem =
    {
      config,
      pkgs,
      ...
    }:
    {
      devShells.default = pkgs.mkShell {
        inputsFrom = [
          config.treefmt.build.devShell
        ];

        packages = with pkgs; [
          bash-language-server
          fennel-ls
          luaPackages.fennel
          nixd
          sops
        ];
      };
    };
}
