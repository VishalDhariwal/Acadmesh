# Connecting External AI Clients to StudyOS Remote MCP

StudyOS exposes a **Remote MCP Server** over **Streamable HTTP** at `/mcp` (e.g., `https://studyos.your-university.edu/mcp` or `http://localhost:8000/mcp`).

> **Important Compatibility Note:** Not every free-tier consumer chat app or mobile client supports custom Remote MCP servers yet. Support depends on the client platform and plan tier. Always verify live tool discovery against your target client version.

---

## 1. Authentication Options

StudyOS supports two authentication mechanisms on `/mcp`:

1. **Personal Access Tokens (PATs) — Recommended for IDE & CLI Clients**
   - Sign in to the StudyOS Web Dashboard → **MCP Configuration** (`/mcp`).
   - Generate a scoped token (`mcp:read`, `mcp:progress`). Copy the `stu_live_...` secret once.
   - Tokens are stored hashed (`SHA-256`) and can be revoked immediately from the dashboard.

2. **OAuth 2.1 + PKCE (`S256`) — For Web Remote MCP Connectors**
   - StudyOS exposes RFC 9728 / RFC 8414 metadata at:
     - `GET /.well-known/oauth-protected-resource`
     - `GET /.well-known/oauth-authorization-server`
     - `POST /oauth/register` (Dynamic Client Registration)
     - `POST /oauth/authorize` & `POST /oauth/token`

---

## 2. Client Setup Snippets (Bearer PAT)

### Cursor / Claude Code / Gemini CLI / Windsurf

Add StudyOS to your client's MCP JSON configuration:

```json
{
  "mcpServers": {
    "studyos": {
      "type": "streamable-http",
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer stu_live_YOUR_TOKEN_HERE"
      }
    }
  }
}
```

### Desktop Clients Requiring `stdio` Bridge (`mcp-remote`)

For desktop apps that only launch local stdio MCP commands:

```json
{
  "mcpServers": {
    "studyos": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://localhost:8000/mcp",
        "--header",
        "Authorization: Bearer stu_live_YOUR_TOKEN_HERE"
      ]
    }
  }
}
```

---

## 3. Available MCP Tools (Phase 4)

- **Course Discovery:** `list_courses`, `get_course_details`, `get_course_outline`
- **Academic Structure:** `get_unit_outline`, `get_topic_outline`, `get_topic_prerequisites`
- **Academic Retrieval (with Strict Citations):** `search_course_material`, `get_concept`, `get_formula_and_derivation`, `get_solved_examples`, `get_pyqs`, `get_topic_summary`

---

## 4. Security Guarantees

- Database credentials and raw storage keys are never exposed through MCP.
- Every tool enforces student permissions, course publishing/enrollment rules, and `verification_status = 'approved'` filtering.
- Revoking a token immediately returns `401 Unauthorized` on subsequent `/mcp` calls.
