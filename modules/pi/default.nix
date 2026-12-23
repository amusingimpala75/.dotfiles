{
  inputs,
  ...
}:
{
  flake.modules.homeManager.pi =
    {
      config,
      pkgs,
      ...
    }:
    let
      config-dir = ".config/pi/agent";
    in
    {
      imports = [
        "${inputs.home-manager}/modules/programs/pi-coding-agent.nix"
      ];

      programs.pi-coding-agent = {
        enable = true;
        context = ./global-agents.md;
        configDir = "${config.home.homeDirectory}/${config-dir}";
        models.providers.openrouter.apiKey = "!cat ${config.sops.secrets.openrouter_api_key.path}";
        package = pkgs.unstable.pi-coding-agent;
        settings = {
          defaultModel = "gpt-6.1-sol";
          defaultProvider = "openai-codex";
          defaultThinkingLevel = "medium";
          defaultTools = [
            "+codemode"
            "+tool_search"
          ];
          enableInstallTelemetry = false;
          extensions =
            with pkgs;
            with pi-extensions;
            [
              commands
              notify
              pi-warden
              pi-typesafe
              pi-sandbox
              pi-usage
              plan-mode
              subagent
              tools
            ];
          quietStartup = "header";
          tuiMode = "regular";
        };
      };

      sops.secrets.openrouter_api_key = { };
      sops.secrets."openrouter-free" = { };
      sops.templates."pi-typesafe-auth.json" = {
        path = "${config.home.homeDirectory}/${config-dir}/pi-typesafe/auth.json";
        mode = "0600";
        content = builtins.toJSON {
          keys = {
            openrouter = config.sops.placeholder."openrouter-free";
          };
        };
      };

      home = {
        sessionVariables = {
          PI_AGENT_DIR = "${config.home.homeDirectory}/${config-dir}/sessions"; # Stupid ccusage
          PI_OFFLINE = 1;
          PI_TYPESAFE_ENABLED = 1;
          PI_TYPESAFE_BACKEND = "openrouter";
          PI_TYPESAFE_MODEL = "perplexity/pplx-decider-v1.3:free";
        };

        packages =
          with pkgs;
          [
            ccusage
          ]
          ++ (lib.optionals pkgs.stdenv.hostPlatform.isLinux (
            with pkgs;
            [
              bubblewrap
              socat
            ]
          ));

        file."${config-dir}/pi-warden/config.json".text = builtins.toJSON {
          typesafeBackend = {
            label = "OpenRouter free decisions";
            host = "https://openrouter.ai";
            path = "/api/alpha/decisions";
            # Also the stored credential id: share pi-typesafe's openrouter entry.
            keyEnv = "openrouter";
            defaultModel = "perplexity/pplx-decider-v1.3:free";
          };
          typesafe = true;
          timeoutMs = 30000;
        };

        # Custom agents and skills remain mutable, out-of-store resources.
        file."${config-dir}/agents".source =
          config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/modules/pi/agents";
        file."${config-dir}/skills".source =
          config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/modules/pi/skills";
        file."${config-dir}/sandbox.json".source =
          config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/modules/pi/sandbox.json";
      };
    };
}
