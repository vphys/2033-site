# Metro 2033 Redux — World Texture Remaster Site

Pure static website + portable starter kit (`metro-world-textures-kit.tar.gz`) enabling contributors and their coding agents (Claude Code, etc.) to locate their own Metro 2033 Redux install, inspect world textures by level (excluding humans, monsters, weapons, and UI), and generate 4K PBR textures quietly in the background.

## Preview Locally

No build step or Node.js required:

```bash
python3 -m http.server 8040
```

Then open `http://127.0.0.1:8040/` or point Claude Code at `http://127.0.0.1:8040/AGENT.md`.

## Deploy Anywhere

Upload this folder directly to any static host:
- **GitHub Pages:** push this directory to `gh-pages` or `docs/`
- **Cloudflare Pages / Netlify / Vercel:** deploy as a static directory with no build command

## Legal & Safety Note

This site contains **zero** copyrighted Metro 2033 Redux game assets and **zero** personal information. Every contributor reads their own local copy of the game strictly read-only and downloads CC0 scans directly from Poly Haven and ambientCG.
