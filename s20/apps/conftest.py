# the Android apps' host checks run in their GitHub workflows (.github/workflows/build-*-hud*.yml), not under pytest
collect_ignore_glob = ["*"]
