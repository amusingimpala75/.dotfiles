{
  inputs,
  ...
}:
{
  flake.modules.homeManager.pi =
    {
      config,
      lib,
      pkgs,
      ...
    }:
    let
      config-dir = ".config/pi/agent";
      rex = inputs.rex.packages.${pkgs.stdenv.hostPlatform.system}.rex;
      rex-skill = pkgs.runCommand "rex-skill-${rex.version}" { } ''
        export HOME="$TMPDIR/home"
        export XDG_CONFIG_HOME="$HOME/.config"
        export PI_CODING_AGENT_DIR="$HOME/pi"
        mkdir -p "$HOME"
        ${lib.getExe rex} skill setup --agent pi
        mkdir -p "$out"
        cp "$HOME/.agents/skills/rex/SKILL.md" "$out/SKILL.md"
      '';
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
              pi-lumiere
              pi-warden
              pi-typesafe
              pi-sandbox
              pi-usage
              plan-mode
              subagent
              tools
            ];
          skills = [
            "${pkgs.lumiere.src}/src/skill"
            rex-skill
          ]
          ++ (map (name: ./skills/${name}) (builtins.attrNames (builtins.readDir ./skills)));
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
            lumiere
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
        file."${config-dir}/sandbox.json".source =
          config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/modules/pi/sandbox.json";
      };
    };

  flake-file.inputs.lumiere = {
    url = "github:aduverger/lumiere";
    inputs.nixpkgs.follows = "nixpkgs";
  };
}
