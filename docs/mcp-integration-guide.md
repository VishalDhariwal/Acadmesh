# Connecting External AI Clients to StudyOS MCP

StudyOS supports **Desktop Local MCP** (zero-server, privacy-first) as well as **Remote Institutional MCP**.

---

## 1. Honest Client Compatibility Matrix

| AI Client | Recommended Transport | Works Directly with Laptop Local MCP? | Notes |
| --- | --- | --- | --- |
| **Claude Desktop** | `stdio` (`studyos-mcp`) | Yes (Native) | Add JSON config under `claude_desktop_config.json`. |
| **Cursor / Windsurf / VS Code / Antigravity** | `stdio` or Local Streamable HTTP (`http://127.0.0.1:8765/mcp`) | Yes (Native) | Both transports tested end-to-end. |
| **Local ChatGPT / Desktop MCP Bridges** | `stdio` or Loopback HTTP | Yes | Uses local process or bridge (`mcp-remote`). |
| **Cloud Browser ChatGPT / Claude.ai Connectors** | Public HTTPS Streamable HTTP | **No direct `127.0.0.1` access** | Cloud servers cannot reach `127.0.0.1` on your laptop without an opt-in HTTPS tunnel (e.g. Cloudflare Tunnel / ngrok) or a hosted Remote StudyOS instance. |

---

## 2. Desktop Local MCP Setup (18 Tools)

### Option A — `stdio` Transport (`studyos-mcp` or `python -m app.cli local-mcp-stdio`)

Recommended for **Claude Desktop**, **Cursor**, **Windsurf**, and **VS Code**:

```json
{
  "mcpServers": {
    "studyos-local": {
      "command": "studyos-mcp",
      "args": []
    }
  }
}
```

Or without global PATH installation:

```json
{
  "mcpServers": {
    "studyos-local": {
      "command": "python",
      "args": ["-m", "app.cli", "local-mcp-stdio"]
    }
  }
}
```

### Option B — Local Streamable HTTP (`http://127.0.0.1:8765/mcp`)

When StudyOS Desktop (or `python -m app.cli local-serve --port 8765`) is running:

```json
{
  "mcpServers": {
    "studyos-local": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

---

## 3. Complete 18-Tool Catalog

- **Course Discovery:** `list_courses`, `get_course_details`, `get_course_outline`
- **Academic Structure:** `get_unit_outline`, `get_topic_outline`, `get_topic_prerequisites`
- **Academic Retrieval (Auto-Scoped to Selected MCP Courses):** `search_course_material`, `get_concept`, `get_formula_and_derivation`, `get_solved_examples`, `get_pyqs`, `get_topic_summary`
- **Student Learning Progress (Explicit Confirmation Required):** `get_learning_progress`, `update_learning_progress`, `get_next_learning_topic`, `get_revision_topics`
- **Private Personal Notes:** `save_personal_note`, `list_personal_notes`

> **Default Course Scoping:** When `course_id` and `course_code` are omitted on retrieval tools, StudyOS automatically searches only the courses you added via **Add to MCP** (`selected_mcp_courses`), combining downloaded university packages and private local notes with distinct provenance.

---

## 4. Remote Institutional MCP Setup (`/mcp`, Streamable HTTP)

For centralized university deployments, `/mcp` supports:

1. **Personal Access Tokens (`stu_live_...`)** via `Authorization: Bearer stu_live_...`
2. **OAuth 2.1 + PKCE (`S256`)** via `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`, `/oauth/register`, `/oauth/authorize`, and `/oauth/token`.

```json
{
  "mcpServers": {
    "studyos": {
      "type": "streamable-http",
      "url": "https://studyos.your-university.edu/mcp",
      "headers": {
        "Authorization": "Bearer stu_live_YOUR_TOKEN_HERE"
      }
    }
  }
}
```
