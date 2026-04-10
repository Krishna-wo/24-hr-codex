const views = { map: document.getElementById('map-view'), report: document.getElementById('report-view'), dashboard: document.getElementById('dashboard-view') };
const navBtns = document.querySelectorAll('.nav-btn');
const modal = document.getElementById('incident-modal');
const modalContent = document.getElementById('modal-content');

let map;
let pickerMap;
let pickerMarker;
let selectedCoords = null;
let markersLayer;

function colorBySeverity(severity) {
  if (severity === 'Critical') return 'red';
  if (severity === 'Medium') return 'yellow';
  return 'green';
}

function showView(name) {
  Object.entries(views).forEach(([k, el]) => el.classList.toggle('active', k === name));
  navBtns.forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  if (name === 'dashboard') loadDashboard();
  if (name === 'map') setTimeout(() => map.invalidateSize(), 50);
  if (name === 'report') setTimeout(() => pickerMap.invalidateSize(), 50);
}

navBtns.forEach((btn) => btn.addEventListener('click', () => showView(btn.dataset.view)));

function makeIcon(color) {
  return L.divIcon({ className: 'custom-pin', html: `<div style="width:16px;height:16px;border-radius:50%;background:${color};border:2px solid #fff;box-shadow:0 0 0 2px rgba(0,0,0,.2)"></div>`, iconSize: [16, 16] });
}

function openModal(incident) {
  modalContent.innerHTML = `
    <h3>${incident.type}</h3>
    <p><strong>Severity:</strong> ${incident.severity}</p>
    <p><strong>Description:</strong> ${incident.description}</p>
    <p><strong>Timestamp:</strong> ${new Date(incident.timestamp).toLocaleString()}</p>
    <p><strong>Status:</strong> ${incident.status}${incident.verified ? ' / VERIFIED' : ''}</p>
    <p><strong>Estimated response:</strong> ${incident.estimated_response_time}</p>
    <p><strong>Votes:</strong> <span id="vote-count">${incident.votes}</span></p>
    <div class="vote-wrap">
      <button data-vote="1" data-id="${incident.id}">Upvote</button>
      <button data-vote="-1" data-id="${incident.id}">Downvote</button>
    </div>
    ${incident.photo_url ? `<img src="${incident.photo_url}" alt="Incident image"/>` : ''}
  `;
  modal.classList.remove('hidden');
  modalContent.querySelectorAll('button[data-vote]').forEach((b) => b.addEventListener('click', voteIncident));
}

modal.addEventListener('click', (e) => { if (e.target === modal) modal.classList.add('hidden'); });

async function voteIncident(e) {
  const id = Number(e.target.dataset.id);
  const delta = Number(e.target.dataset.vote);
  await fetch('/api/vote', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, delta }) });
  await loadIncidents();
  modal.classList.add('hidden');
}

async function loadIncidents() {
  const incidents = await (await fetch('/api/incidents')).json();
  markersLayer.clearLayers();
  incidents.forEach((i) => {
    const marker = L.marker([i.latitude, i.longitude], { icon: makeIcon(colorBySeverity(i.severity)) });
    marker.on('click mouseover', () => openModal(i));
    markersLayer.addLayer(marker);
  });
}

function initMap() {
  map = L.map('map').setView([14.5995, 120.9842], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap' }).addTo(map);
  markersLayer = L.layerGroup().addTo(map);

  pickerMap = L.map('picker-map').setView([14.5995, 120.9842], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap' }).addTo(pickerMap);

  pickerMap.on('click', (e) => {
    selectedCoords = e.latlng;
    if (pickerMarker) pickerMarker.setLatLng(e.latlng);
    else pickerMarker = L.marker(e.latlng).addTo(pickerMap);
    document.getElementById('coords-label').textContent = `${e.latlng.lat.toFixed(6)}, ${e.latlng.lng.toFixed(6)}`;
  });
}

async function compressImage(file, maxWidth = 1280, quality = 0.75) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, maxWidth / bitmap.width);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  const ctx = canvas.getContext('2d');
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality));
  return new File([blob], `compressed-${Date.now()}.jpg`, { type: 'image/jpeg' });
}

async function geolocate() {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(
      (pos) => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
      reject,
      { enableHighAccuracy: true }
    );
  });
}

document.getElementById('locate-btn').addEventListener('click', async () => {
  try {
    const coords = await geolocate();
    map.flyTo([coords.lat, coords.lng], 15, { duration: 1.2 });
  } catch {
    alert('Unable to get location');
  }
});

document.getElementById('search-btn').addEventListener('click', async () => {
  const q = document.getElementById('search-input').value.trim();
  if (!q) return;
  const res = await fetch(`https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(q)}`);
  const data = await res.json();
  if (data.length) map.flyTo([Number(data[0].lat), Number(data[0].lon)], 14, { duration: 1.2 });
});

document.getElementById('report-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.target;
  const fd = new FormData();
  let coords = selectedCoords;
  if (!coords) {
    try {
      coords = await geolocate();
      coords = { lat: coords.lat, lng: coords.lng };
    } catch {
      alert('Select location on map or enable GPS');
      return;
    }
  }
  fd.append('latitude', coords.lat);
  fd.append('longitude', coords.lng);
  fd.append('type', form.type.value);
  fd.append('severity', form.severity.value);
  fd.append('description', form.description.value);

  const fileInput = document.getElementById('photo');
  if (fileInput.files[0]) {
    const compressed = await compressImage(fileInput.files[0]);
    fd.append('photo', compressed);
  }

  const res = await fetch('/api/report', { method: 'POST', body: fd });
  if (!res.ok) return alert('Failed to submit');
  form.reset();
  selectedCoords = null;
  document.getElementById('coords-label').textContent = 'No location selected';
  if (pickerMarker) { pickerMap.removeLayer(pickerMarker); pickerMarker = null; }
  await loadIncidents();
  showView('map');
});

async function updateStatus(id, mode) {
  await fetch(`/api/incidents/${id}/${mode}`, { method: 'PATCH' });
  await loadDashboard();
  await loadIncidents();
}

async function loadDashboard() {
  const data = await (await fetch('/api/dashboard')).json();
  document.getElementById('total-count').textContent = data.total;
  document.getElementById('critical-count').textContent = data.critical;
  document.getElementById('avg-response').textContent = data.average_response_time;
  const list = document.getElementById('incident-list');
  list.innerHTML = '';
  data.incidents.forEach((i) => {
    const color = colorBySeverity(i.severity);
    const row = document.createElement('div');
    row.className = 'row';
    row.innerHTML = `
      <div class="meta">
        <strong>${i.type}</strong>
        <span class="badge ${color}">${i.severity}</span>
        <small>${new Date(i.timestamp).toLocaleString()} • ${i.status}</small>
      </div>
      <div>
        <button data-id="${i.id}" data-mode="under-response">Under Response</button>
        <button data-id="${i.id}" data-mode="resolve">Resolved</button>
      </div>
    `;
    row.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => updateStatus(b.dataset.id, b.dataset.mode)));
    list.appendChild(row);
  });
}

initMap();
loadIncidents();
