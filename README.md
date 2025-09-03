---
title: Energy Data MCP Server
emoji: ⚡
colorFrom: blue
colorTo: green
sdk: gradio
sdk_version: 5.44.1
app_file: app.py
pinned: false
short_description: MCP server for Smart Meter Texas energy data analysis
---

# ⚡ Energy Data MCP Server

A Model Context Protocol (MCP) server that exposes Smart Meter Texas energy usage data through both:
1. **MCP API endpoints** for AI agents and applications
2. **Gradio web interface** for manual testing and exploration

## 🚀 Features

### MCP API Endpoints
- `GET /health` - Health check
- `GET /mcp/tools` - List available MCP tools
- `POST /mcp/call/{tool_name}` - Call MCP tools

### Available MCP Tools
- **query_energy_data**: Flexible data querying with filters and aggregations
- **get_usage_summary**: Quick overviews of energy usage data

### Gradio Interface
- Interactive web UI for testing MCP tools
- Real-time database connectivity
- JSON response viewer

## 🔧 Environment Variables

Required for database connection:
- `SUPABASE_DB_HOST`: Database host
- `SUPABASE_DB_PORT`: Database port (default: 5432)
- `SUPABASE_DB_NAME`: Database name
- `SUPABASE_DB_USER`: Database user
- `SUPABASE_DB_PASSWORD`: Database password

## 📊 Data Source

- **Smart Meter Texas**: 15-minute interval energy usage data
- **TimescaleDB**: Time-series PostgreSQL database
- **Real-time**: Live connection to current data

## 🌐 Access

- **Gradio UI**: http://localhost:7860
- **MCP API**: http://localhost:8000
- **Health Check**: http://localhost:8000/health

## 🔗 Integration

This MCP server can be consumed by:
- AI chat applications (like the Energy Chat app)
- Claude Desktop with MCP support
- Custom applications via HTTP API
- Other MCP-compatible tools

## 🛠️ Local Development

```bash
# Install dependencies
pip install -r requirements.txt

# Set environment variables in .env file
# Run the app
python app.py
```

## 📈 Usage Examples

### Test via Gradio UI
1. Open http://localhost:7860
2. Use the tabs to test different MCP tools
3. View JSON responses in real-time

### Test via API
```bash
# Health check
curl http://localhost:8000/health

# List tools
curl http://localhost:8000/mcp/tools

# Call a tool
curl -X POST http://localhost:8000/mcp/call/get_usage_summary \
  -H "Content-Type: application/json" \
  -d '{"period": "all"}'
```

---

**🔌 Ready to power your energy data analysis!**
