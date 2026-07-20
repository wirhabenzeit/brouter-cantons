"""Self-contained Leaflet HTML templates for the `map` commands."""

# Two routes over OSM tiles, with a legend showing km/ascent for each.
COMPARE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<style>
  html,body,#map{{margin:0;height:100%;width:100%}}
  .legend{{background:white;padding:8px 10px;font:13px/1.4 sans-serif;
    box-shadow:0 1px 4px rgba(0,0,0,.2);border-radius:4px}}
  .legend .row{{display:flex;align-items:center;gap:6px;margin:2px 0}}
  .legend .sw{{width:18px;height:4px;border-radius:2px}}
  .legend .dot{{width:10px;height:10px;border-radius:50%;border:1px solid #333}}
  .legend b{{font-size:14px}}
</style></head><body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
  var map = L.map('map').setView([46.8, 8.2], 8);
  L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
    {{attribution:'© OpenStreetMap', maxZoom:18}}).addTo(map);

  var baseline = {baseline_coords};
  var optimized = {optimized_coords};
  var baseline_wpts = {baseline_wpts};
  var optimized_wpts = {optimized_wpts};

  function latlngs(c) {{ return c.map(function(p){{ return [p[1], p[0]]; }}); }}

  var b = L.polyline(latlngs(baseline), {{color:'#1f77b4', weight:4, opacity:.7}}).addTo(map);
  var o = L.polyline(latlngs(optimized), {{color:'#d62728', weight:4, opacity:.7}}).addTo(map);
  b.bindTooltip("baseline (derived midpoints)");
  o.bindTooltip("DP-optimized");

  baseline_wpts.forEach(function(w) {{
    L.circleMarker([w.lat, w.lon],
      {{radius:5, color:'#1f77b4', fillColor:'#a6cee3', fillOpacity:.9, weight:2}})
      .bindPopup("baseline: " + w.name).addTo(map);
  }});
  optimized_wpts.forEach(function(w) {{
    L.circleMarker([w.lat, w.lon],
      {{radius:6, color:'#d62728', fillColor:'#fdae61', fillOpacity:.9, weight:2}})
      .bindPopup("optimized: " + w.name).addTo(map);
  }});

  map.fitBounds(b.getBounds().extend(o.getBounds()));

  var legend = L.control({{position:'topright'}});
  legend.onAdd = function(){{
    var d = L.DomUtil.create('div', 'legend');
    d.innerHTML = `<b>{title}</b><br>
      <div class="row"><span class="sw" style="background:#1f77b4"></span>baseline: {b_km} km, {b_asc} m</div>
      <div class="row"><span class="sw" style="background:#d62728"></span>DP-optimized: {o_km} km, {o_asc} m</div>
      <div class="row"><span class="dot" style="background:#a6cee3"></span>baseline waypoint</div>
      <div class="row"><span class="dot" style="background:#fdae61"></span>optimized waypoint</div>`;
    return d;
  }};
  legend.addTo(map);
</script></body></html>
"""

# Canton outlines + routes, no basemap tiles — for a clean overview of coverage.
CANTONS_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<style>
  html,body,#map{{margin:0;height:100%;width:100%;background:#fafafa}}
  .leaflet-container{{background:#fafafa}}
  .legend{{background:white;padding:8px 10px;font:13px/1.4 sans-serif;
    box-shadow:0 1px 4px rgba(0,0,0,.15);border-radius:4px}}
  .legend .row{{display:flex;align-items:center;gap:6px;margin:2px 0}}
  .legend .sw{{width:18px;height:4px;border-radius:2px}}
  .legend b{{font-size:14px}}
  .canton-label{{font:10px/1 sans-serif;color:#666;text-shadow:0 0 2px white,0 0 2px white}}
</style></head><body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
  var map = L.map('map', {{zoomControl:true, attributionControl:false}}).setView([46.8, 8.2], 8);

  var cantons = {cantons};
  L.geoJSON(cantons, {{
    style: {{color:'#888', weight:1, fill:true, fillColor:'#eee', fillOpacity:.4}},
    onEachFeature: function(f, layer) {{
      layer.bindTooltip(f.properties.name);
      var c = layer.getBounds().getCenter();
      L.marker(c, {{icon: L.divIcon({{
        className:'canton-label', html: f.properties.short, iconSize:[24,12]
      }})}}).addTo(map);
    }}
  }}).addTo(map);

  var baseline = {baseline_coords};
  var optimized = {optimized_coords};
  function latlngs(c){{ return c.map(function(p){{ return [p[1], p[0]]; }}); }}
  var b = L.polyline(latlngs(baseline), {{color:'#1f77b4', weight:3, opacity:.8}}).addTo(map);
  var o = L.polyline(latlngs(optimized), {{color:'#d62728', weight:3, opacity:.8}}).addTo(map);

  ({baseline_wpts}).forEach(function(w){{
    L.circleMarker([w.lat, w.lon],
      {{radius:4, color:'#1f77b4', fillColor:'#fff', fillOpacity:1, weight:2}})
      .bindPopup("baseline: " + w.name).addTo(map);
  }});
  ({optimized_wpts}).forEach(function(w){{
    L.circleMarker([w.lat, w.lon],
      {{radius:5, color:'#d62728', fillColor:'#fff', fillOpacity:1, weight:2}})
      .bindPopup("optimized: " + w.name).addTo(map);
  }});

  map.fitBounds(b.getBounds().extend(o.getBounds()));

  var legend = L.control({{position:'topright'}});
  legend.onAdd = function(){{
    var d = L.DomUtil.create('div', 'legend');
    d.innerHTML = `<b>{title}</b><br>
      <div class="row"><span class="sw" style="background:#1f77b4"></span>baseline: {b_km} km / {b_asc} m</div>
      <div class="row"><span class="sw" style="background:#d62728"></span>optimized: {o_km} km / {o_asc} m</div>`;
    return d;
  }};
  legend.addTo(map);
</script></body></html>
"""
