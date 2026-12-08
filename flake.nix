{
  description = "Reproducible video encoder benchmark";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
  inputs.vmaf = {
    url = "github:Netflix/vmaf/v3.2.1";
    flake = false;
  };
  outputs =
    { nixpkgs, vmaf, ... }:
    let
      each = nixpkgs.lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];
      scorer =
        pkgs:
        pkgs.libvmaf.overrideAttrs {
          version = "3.2.1";
          src = vmaf.outPath;
          sourceRoot = "source/libvmaf";
          nativeBuildInputs = [
            pkgs.meson
            pkgs.ninja
            pkgs.nasm
            pkgs.vim
            pkgs.python3
          ];
        };
    in
    {
      packages = each (system: {
        vmaf = scorer nixpkgs.legacyPackages.${system};
      });
      devShells = each (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          default = pkgs.mkShell {
            packages = [
              (scorer pkgs)
              pkgs.ffmpeg-full
              pkgs.python315
              pkgs.uv
              pkgs.prek
              pkgs.nodejs
              pkgs.git
              pkgs.gh
            ];
            UV_PYTHON_DOWNLOADS = "never";
            SSL_CERT_FILE = "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";
            shellHook = pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux ''
              export LD_LIBRARY_PATH="${
                pkgs.lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib ]
              }''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
            '';
          };
        }
      );
    };
}
