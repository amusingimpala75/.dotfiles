{
  inputs,
  self,
  ...
}:
let
  baseDomain = "amusingimpala.com";
  headscaleSubdomain = "headscale";
  mdnsSubdomain = "tail";
  ipv4Addr = "108.61.194.113";
  ipv6Addr = "2001:19f0:8000:1df8:5400:7ff:fe19:5588";
in
{
  # Because of limited disk space, you need to make a Vultr vm
  # from the nixos iso to avoid kexec, and run:
  # nix run nixos-anywhere -- \
  #   --flake .#haldir \
  #   --target-host nixos@<ip> \
  #   --no-disko-deps.
  # subsequent changes can be made with:
  # nh os switch .#haldir \
  #   --target-host nixos@<ip> \
  #   --elevation-strategy passwordless
  flake.nixosConfigurations =
    let
      domain = "${headscaleSubdomain}.${baseDomain}";
    in
    self.lib.mkNixos "x86_64-linux" "haldir" (
      {
        config,
        lib,
        ...
      }:
      {
        imports = with self.modules.nixos; [
          haldir-disko
          inputs.headscale.nixosModules.default
          inputs.sops-nix.nixosModules.sops
          ssh
        ];

        services = {
          # Login through the app or:
          # tailscale up --login-server headscale.amusingimpala.com
          # and following prompts / webpage prompts.
          headscale = {
            enable = true;
            settings = {
              derp = {
                # Advertise only Haldir's embedded relay.
                urls = [ ];
                paths = [ ];
                server = {
                  enabled = true;
                  region_id = 999;
                  region_code = "haldir";
                  region_name = "Haldir";
                  add_region_to_map = true;
                  verify_clients = true;
                  stun_listen_addr = "0.0.0.0:3478";
                  private_key_path = "/var/lib/headscale/derp_server_private.key";
                  ipv4 = ipv4Addr;
                  ipv6 = ipv6Addr;
                };
              };
              dns = {
                base_domain = "${mdnsSubdomain}.${baseDomain}";
                certificates = {
                  enabled = true;
                  zone = "amusingimpala.com";
                };
                challenge.provider = {
                  name = "cloudflare";
                  api_token = "file:${config.sops.secrets."cloudflare_api_token".path}";
                };
                nameservers.global = [
                  # Cloudflare
                  # "1.1.1.1"
                  # Google
                  # "8.8.8.8"
                  # Quad9
                  # "9.9.9.9"
                  # dnsforge.de
                  "49.12.223.2"
                  "49.12.43.208"
                  "2a01:4f8:c17:4fbc::2"
                  "2a01:4f8:c012:ed89::208"
                ];
              };
              listen_addr = "127.0.0.1:8080";
              logtail.enabled = false;
              server_url = "https://${domain}";
              unix_socket_permission = "0770";
            };
          };

          nginx.enable = true;
          nginx.virtualHosts.${domain} = {
            forceSSL = true;
            enableACME = true;
            locations = {
              "/" = {
                proxyPass = "http://${config.services.headscale.settings.listen_addr}";
                proxyWebsockets = true;
                extraConfig = ''
                  proxy_read_timeout 3600s;
                  proxy_send_timeout 3600s;
                  proxy_buffering off;
                '';
              };
            };
          };
        };

        sops = {
          defaultSopsFile = "${self}/secrets/haldir.yaml";
          secrets."cloudflare_api_token" = {
            owner = config.services.headscale.user;
            group = config.services.headscale.group;
            mode = "0400";
            restartUnits = [ "headscale.service" ];
          };
          age.sshKeyFile = "/etc/ssh/ssh_host_ed25519_key";
        };

        networking = {
          firewall = {
            allowedTCPPorts = [
              80
              443
            ];
            allowedUDPPorts = [ 3478 ];
          };

          interfaces.enp1s0.ipv6.addresses = [
            {
              address = ipv6Addr;
              prefixLength = 64;
            }
          ];
          useDHCP = true;
        };

        security = {
          acme = {
            acceptTerms = true;
            defaults.email = "admin@${baseDomain}";
          };
          sudo.wheelNeedsPassword = false;
        };

        users.users = {
          nixos = {
            extraGroups = [
              "headscale"
              "wheel"
            ];
            isNormalUser = true;
            openssh.authorizedKeys.keyFiles = map (key: ../../ssh/keys + "/${key}") [
              "lukemurray@finarfin.pub"
            ];
          };
        };

        nix = {
          registry = lib.mkForce { };
          settings.trusted-users = [
            "nixos"
            "root"
          ];
        };

        boot = {
          loader = {
            efi = {
              canTouchEfiVariables = true;
              efiSysMountPoint = "/boot/efi";
            };
            grub = {
              enable = true;
              efiSupport = true;
              device = "nodev";
            };
          };

          initrd.availableKernelModules = [
            "virtio_pci"
            "virtio_blk"
            "virtio_scsi"
            "sd_mod"
          ];
        };

        swapDevices = [
          {
            device = "/swapfile";
            size = 2 * 1024; # 2 GB
          }
        ];

        system.stateVersion = "26.11";
      }
    );

  cloudflare-dns.${baseDomain} = {
    # Headscale manages ACME challenge records throughout this subtree.
    ${mdnsSubdomain}.ignore = true;

    ${headscaleSubdomain} = {
      A = map (content: { inherit content; }) [
        ipv4Addr
      ];
      AAAA = map (content: { inherit content; }) [
        ipv6Addr
      ];
    };
  };

  # I would really like this to follow normal nixpkgs,
  # but then the go version is wrong smh
  flake-file.inputs.headscale.url = "github:juanfont/headscale";
}
