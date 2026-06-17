// Global state
let clients = {};
let groups = {};
let media = [];
let links = [];
let powerSchedules = {};
let powerGroups = {};
let emergencySettings = {};
let currentClientId = null;
let currentGroupId = null;
let currentPowerClientId = null;
let currentPowerGroupId = null;
let socket = null;
const lastScreenshotNotifications = new Map();
const heartbeatToastIds = new Map();
const weekdayLabels = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

function secureFetch(url, options = {}) {
    const headers = new Headers(options.headers || {});
    const method = String(options.method || 'GET').toUpperCase();
    if (csrfToken && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
        headers.set('X-CSRF-Token', csrfToken);
    }
    return fetch(url, {
        ...options,
        headers,
        credentials: 'same-origin'
    });
}

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    initWebSocket();
    loadAllData(true);
    
    // Kein Auto-Refresh mehr - nur noch bei WebSocket-Events
});

// Theme Management
function initTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.documentElement.setAttribute('data-theme', savedTheme);
    updateThemeIcon();
}

function toggleTheme() {
    const currentTheme = document.documentElement.getAttribute('data-theme');
    const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    updateThemeIcon();
}

function updateThemeIcon() {
    const theme = document.documentElement.getAttribute('data-theme');
    const icon = document.querySelector('.theme-icon');
    icon.textContent = theme === 'dark' ? 'Hell' : 'Dunkel';
}

// WebSocket
function initWebSocket() {
    socket = io();
    
    socket.on('connect', () => {
        console.log('WebSocket connected');
    });
    
    socket.on('config_update', (data) => {
        console.log('Config update notification:', data);
        loadClients();
    });
    
    socket.on('screenshot_updated', (data) => {
        console.log('Bild updated:', data);
        if (clients[data.client_id]) {
            clients[data.client_id].last_screenshot = data.timestamp;
            clients[data.client_id].last_seen = data.timestamp;
            clients[data.client_id].reachability_status = 'online';
            clients[data.client_id].connection_status = 'online';
            const match = String(data.screenshot_url || '').match(/\/([^/.]+)\.png(?:\?|$)/);
            if (match) {
                clients[data.client_id].screenshot_file = match[1];
            }
        }
        // Update the specific client card's screenshot
        const clientCard = document.querySelector(`[data-client-id="${data.client_id}"]`);
        if (clientCard) {
            const screenshotBox = clientCard.querySelector('.client-screenshot');
            if (screenshotBox) {
                screenshotBox.classList.remove('no-screenshot');
                let img = screenshotBox.querySelector('img');
                const placeholder = screenshotBox.querySelector('.screenshot-placeholder');
                if (placeholder) {
                    placeholder.remove();
                }
                if (!img) {
                    img = document.createElement('img');
                    img.alt = 'Bild';
                    screenshotBox.prepend(img);
                }
                img.src = `${data.screenshot_url}?t=${new Date().getTime()}`;
            }
            const overlay = clientCard.querySelector('.screenshot-overlay');
            if (overlay) {
                overlay.textContent = formatDate(data.timestamp);
            }
        }
        const now = Date.now();
        const previousNotification = lastScreenshotNotifications.get(data.client_id);
        const isDuplicateNotification = previousNotification
            && previousNotification.timestamp === data.timestamp
            && now - previousNotification.time < 2500;
        const isRapidRepeat = previousNotification
            && now - previousNotification.time < 900;

        if (!isDuplicateNotification && !isRapidRepeat) {
            showNotification('Bild aktualisiert', 'success');
        }
        lastScreenshotNotifications.set(data.client_id, {
            timestamp: data.timestamp,
            time: now
        });
        if (document.getElementById('groups')?.classList.contains('active')) {
            renderGroups();
        }
    });

    socket.on('heartbeat_updated', (data) => {
        const client = clients[data.client_id];
        clearHeartbeatToast(data.client_id);
        if (client) {
            client.last_seen = data.timestamp;
            client.connection_status = data.status || 'online';
            client.reachability_status = data.status || 'online';
            client.is_online = true;
            renderClients();
        } else {
            loadClients();
        }
    });

    socket.on('client_status_updated', (data) => {
        const client = clients[data.client_id];
        if (data.status === 'unreachable') {
            clearHeartbeatToast(data.client_id);
            showNotification(`${getClientDisplayName(data.client_id)} ist nicht erreichbar`, 'error');
        }
        if (client) {
            client.connection_status = data.status;
            client.reachability_status = data.status;
            if (data.last_seen) client.last_seen = data.last_seen;
            renderClients();
        } else {
            loadClients();
        }
    });
}

// Tab Navigation
function switchTab(tabName) {
    // Hide all tabs
    document.querySelectorAll('.tab-content').forEach(tab => {
        tab.classList.remove('active');
    });
    
    // Remove active from all buttons
    document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.classList.remove('active');
    });
    
    // Show selected tab
    document.getElementById(tabName).classList.add('active');
    event.target.classList.add('active');
    
    // Load data for specific tabs
    if (tabName === 'groups') {
        loadGroups();
    } else if (tabName === 'media') {
        loadMedia();
    } else if (tabName === 'links') {
        loadLinks();
    } else if (tabName === 'power-options') {
        loadPowerGroups();
    } else if (tabName === 'activity') {
        loadActivity();
    }
}

// Load All Data
async function loadAllData(requestLiveData = false) {
    await loadPowerSchedules();
    await loadEmergencySettings();
    await loadGroups();
    await loadClients();
    await loadPowerGroups();
    loadMedia();
    loadLinks();

    if (requestLiveData) {
        requestAllScreenshots(false);
    }
}

// Clients Management
async function loadClients() {
    try {
        const response = await secureFetch('/api/clients');
        clients = await response.json();
        renderClients();
    } catch (error) {
        console.error('Error loading clients:', error);
        showNotification('Fehler beim Laden der Monitore', 'error');
    }
}

function renderClients() {
    const grid = document.getElementById('clients-grid');
    
    if (Object.keys(clients).length === 0) {
        grid.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Monitor</div>
                <h3>Keine Monitore verbunden</h3>
                <p>Starte einen Monitor, um zu beginnen</p>
            </div>
        `;
        updateStats(0, 0, 0);
        return;
    }
    
    // Calculate stats
    let onlineCount = 0;
    let offlineCount = 0;
    const totalCount = Object.keys(clients).length;
    
    Object.values(clients).forEach(client => {
        const status = getClientConnectionStatus(client);
        if (status === 'online') {
            onlineCount++;
        } else {
            offlineCount++;
        }
    });
    
    updateStats(onlineCount, offlineCount, totalCount);
    
    grid.innerHTML = Object.values(clients).map(client => {
        const connectionStatus = getClientConnectionStatus(client);
        const isOnline = connectionStatus === 'online';
        const statusLabel = getClientStatusLabel(connectionStatus);
        const screenshotFile = client.screenshot_file || client.id.replace(/[<>:"/\\|?*]/g, '_');
        const hasScreenshot = Boolean(client.last_screenshot || client.screenshot_file);
        const screenshotUrl = `/static/screenshots/${screenshotFile}.png?t=${new Date().getTime()}`;
        const groupInfo = client.group_id ? groups[client.group_id] : null;
        const displayUrl = `${window.location.origin}/display/${encodeURIComponent(client.id)}`;
        const powerGroup = getPowerGroupForClient(client.id);
        const schedule = powerGroup ? powerGroup.schedule : powerSchedules[client.id];
        const scheduleText = schedule && schedule.enabled
            ? `Ruhezustand ${schedule.hibernate_time || '-'} / Neustart ${schedule.restart_time || '-'} / Einschalten ${schedule.wake_time || '-'}`
            : 'Kein Zeitplan';
        const scheduleSource = powerGroup ? `Zeitplan-Gruppe: ${powerGroup.name}` : 'Direkt am Monitor';
        
        // Display name priority: custom_name > hostname
        const displayName = client.custom_name || client.hostname;
        const subtitle = client.subtitle || '';
        const clientId = String(client.id || '');
        const safeClientId = escapeHtml(clientId);
        const safeHostname = escapeHtml(String(client.hostname || '').toLowerCase());
        const safeCustomName = escapeHtml(String(client.custom_name || '').toLowerCase());
        const safeSubtitleData = escapeHtml(String(client.subtitle || '').toLowerCase());
        const safeDisplayName = escapeHtml(displayName);
        const safeSubtitle = escapeHtml(subtitle);
        const safeScreenshotUrl = escapeHtml(screenshotUrl);
        const safeScreenshotAction = hasScreenshot
            ? escapeHtml(formatJsCall('showScreenshot', screenshotFile, displayName))
            : escapeHtml(formatJsCall('refreshScreenshot', clientId));
        
        return `
            <div class="client-card ${isOnline ? '' : 'offline'}" 
                 data-client-id="${safeClientId}" 
                 data-hostname="${safeHostname}" 
                 data-custom-name="${safeCustomName}" 
                 data-subtitle="${safeSubtitleData}">
                <div class="client-header">
                    <div class="client-info">
                        <h3>${safeDisplayName}</h3>
                        ${subtitle ? `<div class="client-subtitle">${safeSubtitle}</div>` : ''}
                        <div class="client-id">${safeClientId}</div>
                    </div>
                    <div class="client-status status-${connectionStatus}">
                        <span class="status-indicator"></span>
                        ${escapeHtml(statusLabel)}
                    </div>
                </div>
                
                <div class="client-screenshot" onclick="${safeScreenshotAction}">
                    ${hasScreenshot ? `
                        <img src="${safeScreenshotUrl}"
                             alt="Bild"
                             onerror="this.closest('.client-screenshot').classList.add('no-screenshot'); this.remove();">
                    ` : `
                        <div class="screenshot-placeholder">Bild holen</div>
                    `}
                    <div class="screenshot-overlay">
                        ${formatDate(client.last_screenshot || client.last_seen)}
                    </div>
                </div>
                
                <div class="client-details">
                    <div class="detail-item">
                        <div class="detail-label">IP-Adresse</div>
                        <div class="detail-value">${escapeHtml(client.ip || 'N/A')}</div>
                    </div>
                    <div class="detail-item">
                        <div class="detail-label">Letzter Kontakt</div>
                        <div class="detail-value">${formatDate(client.last_seen)}</div>
                    </div>
                    <div class="detail-item">
                        <div class="detail-label">AnyDesk ID</div>
                        <div class="detail-value">${escapeHtml(client.anydesk_id || 'Nicht gesetzt')}</div>
                    </div>
                    <div class="detail-item">
                        <div class="detail-label">Gruppe</div>
                        <div class="detail-value">${escapeHtml(groupInfo ? groupInfo.name : 'Keine')}</div>
                    </div>
                    <div class="detail-item">
                        <div class="detail-label">Netzwerk-Adresse</div>
                        <div class="detail-value">${escapeHtml(client.mac_address || 'Nicht erkannt')}</div>
                    </div>
                    <div class="detail-item">
                        <div class="detail-label">Zeitplan</div>
                        <div class="detail-value">${escapeHtml(scheduleText)}<br><small>${escapeHtml(scheduleSource)}</small></div>
                    </div>
                </div>
                
                <div class="client-details" style="margin-top: 10px; grid-template-columns: 1fr;">
                    <div class="detail-item">
                        <div class="detail-label">Anzeige-URL</div>
                        <div class="detail-value" style="font-size: 11px; word-break: break-all; font-family: monospace;">
                            ${escapeHtml(displayUrl)}
                        </div>
                    </div>
                </div>
                
                <div class="client-actions">
                    <div class="action-group action-group-main">
                        <button class="btn btn-small btn-config" onclick="${escapeHtml(formatJsCall('showConfigModal', clientId))}">Einstellen</button>
                        <button class="btn btn-small btn-remote" onclick="${escapeHtml(formatJsCall('connectAnyDeskForClient', clientId))}">Verbinden</button>
                        <button class="btn btn-small btn-display" onclick="${escapeHtml(formatJsCall('openClientFullscreen', clientId))}">Vollbild</button>
                    </div>

                    <div class="action-group action-group-tools optional-action">
                        <button class="btn btn-small btn-preview" onclick="${escapeHtml(formatJsCall('openClientDisplay', clientId))}">Anzeigen</button>
                        <button class="btn btn-small btn-screenshot" onclick="${escapeHtml(formatJsCall('refreshScreenshot', clientId))}">Bild holen</button>
                        <button class="btn btn-small btn-ping" onclick="${escapeHtml(formatJsCall('requestHeartbeat', clientId))}">Ping</button>
                        <button class="btn btn-small btn-schedule" onclick="${escapeHtml(formatJsCall('showPowerScheduleModal', clientId))}">Zeitplan</button>
                    </div>

                    <div class="action-group action-group-power optional-action">
                        <button class="btn btn-small btn-wake" onclick="${escapeHtml(formatJsCall('wakeClient', clientId))}">Einschalten</button>
                        <button class="btn btn-small btn-restart" onclick="${escapeHtml(formatJsCall('restartClient', clientId))}">Neustart</button>
                        <button class="btn btn-small btn-sleep" onclick="${escapeHtml(formatJsCall('hibernateClient', clientId))}">Ruhezustand</button>
                    </div>

                    <div class="action-group action-group-danger optional-action">
                        <button class="btn btn-small btn-delete" onclick="${escapeHtml(formatJsCall('deleteClient', clientId))}">Löschen</button>
                    </div>

                    <button class="btn btn-small btn-more" onclick="toggleClientOptions(this)">Mehr</button>
                </div>
            </div>
        `;
    }).join('');

    if (document.getElementById('groups')?.classList.contains('active')) {
        renderGroups();
    }
}

function isClientOnline(lastSeen) {
    if (!lastSeen) return false;
    const now = new Date();
    const last = new Date(lastSeen);
    const diffMinutes = (now - last) / 1000 / 60;
    return diffMinutes < 60; // Consider online if seen in last 60 minutes
}

function getClientConnectionStatus(client) {
    if (client.is_online === false && client.connection_status) return client.connection_status;
    if (client.connection_status === 'unreachable' || client.reachability_status === 'unreachable') return 'unreachable';
    if (hasExpiredHeartbeatRequest(client)) return 'unreachable';
    if (!isClientOnline(client.last_seen)) return 'offline';
    return 'online';
}

function hasExpiredHeartbeatRequest(client) {
    if (!client.last_heartbeat_request) return false;
    const requestTime = new Date(client.last_heartbeat_request);
    const responseTime = client.last_heartbeat_response ? new Date(client.last_heartbeat_response) : null;
    if (Number.isNaN(requestTime.getTime())) return false;
    if (responseTime && !Number.isNaN(responseTime.getTime()) && responseTime > requestTime) return false;
    return Date.now() - requestTime.getTime() >= 20000;
}

function getClientStatusLabel(status) {
    const labels = {
        online: 'Online',
        unreachable: 'Nicht erreichbar',
        offline: 'Offline'
    };
    return labels[status] || 'Offline';
}

function getClientDisplayName(clientId) {
    const client = clients[clientId];
    return client ? (client.custom_name || client.hostname || clientId) : clientId;
}

function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    })[char]);
}

function formatJsCall(name, ...args) {
    return `${name}(${args.map(arg => JSON.stringify(String(arg ?? ''))).join(', ')})`;
}

function getClientScreenshotFile(client) {
    return client.screenshot_file || String(client.id || '').replace(/[<>:"/\\|?*]/g, '_');
}

function getClientScreenshotUrl(client) {
    return `/static/screenshots/${getClientScreenshotFile(client)}.png?t=${new Date().getTime()}`;
}

function hasClientScreenshot(client) {
    return Boolean(client.last_screenshot || client.screenshot_file);
}

function getClientStatusSummary(client) {
    const status = getClientConnectionStatus(client);
    const labels = {
        online: 'Gut',
        unreachable: 'Nicht erreichbar',
        offline: 'Offline'
    };
    return {
        status,
        label: labels[status] || 'Offline'
    };
}

function renderScreenshotTile(client, size = 'compact') {
    const displayName = client.custom_name || client.hostname || client.id;
    const subtitle = client.subtitle || client.id;
    const status = getClientStatusSummary(client);
    const hasScreenshot = hasClientScreenshot(client);
    const screenshotFile = getClientScreenshotFile(client);
    const screenshotUrl = getClientScreenshotUrl(client);
    const timestamp = formatDate(client.last_screenshot || client.last_seen);
    const clickAction = hasScreenshot
        ? formatJsCall('showScreenshot', screenshotFile, displayName)
        : formatJsCall('refreshScreenshot', client.id);

    return `
        <button class="group-shot group-shot-${size} status-border-${status.status}" onclick="${escapeHtml(clickAction)}" title="${escapeHtml(displayName)}">
            <span class="group-shot-frame ${hasScreenshot ? '' : 'no-screenshot'}">
                ${hasScreenshot ? `
                    <img src="${escapeHtml(screenshotUrl)}" alt="${escapeHtml(displayName)}" onerror="this.closest('.group-shot-frame').classList.add('no-screenshot'); this.remove();">
                ` : `
                    <span>Bild holen</span>
                `}
            </span>
            <span class="group-shot-meta">
                <strong>${escapeHtml(displayName)}</strong>
                <small>${escapeHtml(subtitle)}</small>
                <span class="group-shot-footer">
                    <span class="mini-status status-${status.status}">${status.label}</span>
                    <span>${escapeHtml(timestamp)}</span>
                </span>
            </span>
        </button>
    `;
}

function showHeartbeatToast(clientId) {
    clearHeartbeatToast(clientId);
    const notification = showNotification(`${getClientDisplayName(clientId)} wird geprüft...`, 'info', {
        autoHide: false
    });
    heartbeatToastIds.set(clientId, notification.id);
}

function clearHeartbeatToast(clientId) {
    const notificationId = heartbeatToastIds.get(clientId);
    if (notificationId) {
        dismissNotification(notificationId);
        heartbeatToastIds.delete(clientId);
    }
}

function formatDate(dateString) {
    if (!dateString) return 'Nie';
    const date = new Date(dateString);
    const now = new Date();
    const diffMs = now - date;
    const diffMins = Math.floor(diffMs / 60000);
    
    if (diffMins < 1) return 'Gerade eben';
    if (diffMins < 60) return `vor ${diffMins} Min.`;
    
    const diffHours = Math.floor(diffMins / 60);
    if (diffHours < 24) return `vor ${diffHours} Std.`;
    
    const diffDays = Math.floor(diffHours / 24);
    if (diffDays < 7) return `vor ${diffDays} Tag(en)`;
    
    return date.toLocaleDateString('de-DE') + ' ' + date.toLocaleTimeString('de-DE');
}

function getPowerGroupForClient(clientId) {
    return Object.values(powerGroups).find(group => (group.client_ids || []).includes(clientId)) || null;
}

function toggleClientOptions(button) {
    const actions = button.closest('.client-actions');
    if (!actions) return;
    actions.classList.toggle('expanded');
    button.textContent = actions.classList.contains('expanded') ? 'Weniger' : 'Mehr';
}

async function refreshScreenshot(clientId) {
    try {
        showNotification('Neuer Screenshot wird angefordert...', 'info');
        
        // Request new screenshot via WebSocket
        const response = await secureFetch(`/api/client/${clientId}/request-screenshot`, {
            method: 'POST'
        });
        
        if (response.ok) {
            showNotification('Screenshot-Anfrage gesendet. Bitte warten...', 'success');
        } else {
            showNotification('Fehler beim Anfordern des Bildes', 'error');
        }
    } catch (error) {
        console.error('Error requesting screenshot:', error);
        showNotification('Fehler beim Anfordern des Bildes', 'error');
    }
}

async function requestHeartbeat(clientId) {
    try {
        showHeartbeatToast(clientId);
        const response = await secureFetch(`/api/client/${clientId}/request-heartbeat`, {
            method: 'POST'
        });

        if (!response.ok) {
            clearHeartbeatToast(clientId);
            showNotification('Fehler beim Ping', 'error');
        }
    } catch (error) {
        console.error('Error requesting heartbeat:', error);
        clearHeartbeatToast(clientId);
        showNotification('Fehler beim Ping', 'error');
    }
}

async function requestAllHeartbeats(showToast = true) {
    try {
        const response = await secureFetch('/api/clients/request-heartbeats', {
            method: 'POST'
        });

        if (showToast) {
            showNotification(response.ok ? 'Monitore werden geprüft...' : 'Fehler beim Prüfen', response.ok ? 'info' : 'error');
        }
    } catch (error) {
        console.error('Error requesting all heartbeats:', error);
        if (showToast) showNotification('Fehler beim Pingen', 'error');
    }
}

async function requestAllScreenshots(showToast = true) {
    try {
        const response = await secureFetch('/api/clients/request-screenshots', {
            method: 'POST'
        });

        if (showToast) {
            showNotification(response.ok ? 'Screenshots werden geholt' : 'Fehler beim Holen der Screenshots', response.ok ? 'success' : 'error');
        }
    } catch (error) {
        console.error('Error requesting all screenshots:', error);
        if (showToast) showNotification('Fehler beim Holen der Screenshots', 'error');
    }
}

function showScreenshot(screenshotFile, hostname) {
    const modal = document.getElementById('screenshot-modal');
    const img = document.getElementById('screenshot-image');
    const title = document.getElementById('screenshot-title');
    
    title.textContent = `Bild - ${hostname}`;
    img.src = `/static/screenshots/${screenshotFile}.png?t=${new Date().getTime()}`;
    
    showModal(modal);
}

function connectAnyDesk(anydeskId) {
    // Open AnyDesk connection page in new window
    const anydeskUrl = `/anydesk/${anydeskId}`;
    window.open(anydeskUrl, '_blank', 'width=600,height=700');
    showNotification(`AnyDesk Verbindung wird geöffnet...`, 'info');
}

function connectAnyDeskForClient(clientId) {
    const client = clients[clientId];
    const anydeskId = (client && client.anydesk_id ? client.anydesk_id : '').trim();
    if (!anydeskId) {
        showNotification('Keine AnyDesk ID gesetzt. Bitte im Einstellen-Fenster eintragen.', 'info');
        showConfigModal(clientId);
        return;
    }
    connectAnyDesk(anydeskId);
}

async function deleteClient(clientId) {
    if (!confirm('Monitor wirklich löschen?')) return;
    
    try {
        const response = await secureFetch(`/api/client/${clientId}/delete`, {
            method: 'DELETE'
        });
        
        if (response.ok) {
            showNotification('Monitor gelöscht', 'success');
            loadClients();
        } else {
            showNotification('Fehler beim Löschen', 'error');
        }
    } catch (error) {
        console.error('Error deleting client:', error);
        showNotification('Fehler beim Löschen', 'error');
    }
}

async function refreshAll() {
    showNotification('Aktualisiere alle Daten...', 'info');
    await loadAllData(true);
    showNotification('Daten aktualisiert', 'success');
}

async function loadPowerSchedules() {
    try {
        const response = await secureFetch('/api/power-schedules');
        powerSchedules = await response.json();
    } catch (error) {
        console.error('Error loading power schedules:', error);
    }
}

async function loadPowerGroups() {
    try {
        const response = await secureFetch('/api/power-groups');
        powerGroups = await response.json();
        renderPowerGroups();
        if (Object.keys(clients).length > 0) {
            renderClients();
        }
    } catch (error) {
        console.error('Error loading power groups:', error);
    }
}

function renderPowerGroups() {
    const container = document.getElementById('power-groups-list');
    if (!container) return;

    const groupsList = Object.values(powerGroups);
    if (groupsList.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Zeit</div>
                <h3>Keine Zeitplan-Gruppen</h3>
                <p>Erstelle Gruppen für gemeinsames Einschalten, Neustarten und Ruhezustand</p>
            </div>
        `;
        return;
    }

    container.innerHTML = groupsList.map(group => {
        const schedule = group.schedule || {};
        const days = formatPowerDays(getPowerScheduleDays(schedule));
        const members = (group.client_ids || []).map(id => clients[id]).filter(Boolean);
        return `
            <div class="group-card power-group-card">
                <div class="group-header">
                    <h3>${escapeHtml(group.name)}</h3>
                    <div style="display: flex; gap: 8px; flex-wrap: wrap;">
                        <button class="btn btn-small btn-primary" onclick="${escapeHtml(formatJsCall('showPowerGroupModal', group.id))}">Bearbeiten</button>
                        <button class="btn btn-small btn-danger" onclick="${escapeHtml(formatJsCall('deletePowerGroup', group.id))}">Löschen</button>
                    </div>
                </div>
                <div class="group-config">
                    <div class="config-label">Zeitplan:</div>
                    <div class="config-value">
                        Status: ${schedule.enabled === false ? 'Aus' : 'Aktiv'}<br>
                        Ruhezustand: ${schedule.hibernate_time || '-'}<br>
                        Neustart: ${schedule.restart_time || '-'}<br>
                        Einschalten: ${schedule.wake_time || '-'}<br>
                        Wochentage: ${escapeHtml(days)}<br>
                        <small>Überschreibt einzelne Zeitpläne für diese Monitore.</small>
                    </div>
                </div>
                <div class="group-members">
                    <strong style="color: var(--text-secondary); font-size: 14px; width: 100%;">Mitglieder (${members.length}):</strong>
                    ${members.length ? members.map(client => `<span class="member-badge">${escapeHtml(client.custom_name || client.hostname)}</span>`).join('') : '<span class="member-badge">Keine Mitglieder</span>'}
                </div>
            </div>
        `;
    }).join('');
}

function renderPowerGroupClientList(selectedClientIds = []) {
    const list = document.getElementById('power-group-clients-list');
    list.innerHTML = Object.values(clients).map(client => {
        const displayName = client.custom_name || client.hostname;
        const checked = selectedClientIds.includes(client.id) ? 'checked' : '';
        const safeClientId = escapeHtml(client.id);
        return `
            <div class="checkbox-item">
                <input type="checkbox" id="power-client-${safeClientId}" value="${safeClientId}" ${checked}>
                <label for="power-client-${safeClientId}">${escapeHtml(displayName)} (${safeClientId})</label>
            </div>
        `;
    }).join('');
}

function setPowerGroupDays(selectedDays = []) {
    const selected = normalizePowerDays(selectedDays).map(day => String(day));
    document.querySelectorAll('#power-group-days input[type="checkbox"]').forEach(input => {
        input.checked = selected.includes(input.value);
    });
}

function getSelectedPowerGroupDays() {
    return Array.from(document.querySelectorAll('#power-group-days input[type="checkbox"]'))
        .filter(input => input.checked)
        .map(input => parseInt(input.value, 10));
}

function normalizePowerDays(days = []) {
    if (!Array.isArray(days)) return [];
    return days
        .map(day => parseInt(day, 10))
        .filter(day => Number.isInteger(day) && day >= 0 && day <= 6);
}

function getPowerScheduleDays(schedule = {}) {
    return normalizePowerDays(schedule.days || schedule.weekdays || []);
}

function formatPowerDays(days = []) {
    const normalizedDays = normalizePowerDays(days);
    if (!normalizedDays.length) return 'Jeden Tag';
    return normalizedDays.map(day => weekdayLabels[day]).filter(Boolean).join(', ');
}

function showPowerGroupModal(groupId = null) {
    currentPowerGroupId = groupId;
    const group = groupId ? powerGroups[groupId] : null;
    const schedule = group ? (group.schedule || {}) : {};

    document.getElementById('power-group-title').textContent = group ? 'Zeitplan-Gruppe bearbeiten' : 'Zeitplan-Gruppe erstellen';
    document.getElementById('power-group-name').value = group ? group.name : '';
    document.getElementById('power-group-enabled').checked = schedule.enabled !== false;
    document.getElementById('power-group-hibernate-time').value = schedule.hibernate_time || '';
    document.getElementById('power-group-restart-time').value = schedule.restart_time || '';
    document.getElementById('power-group-wake-time').value = schedule.wake_time || '';
    setPowerGroupDays(getPowerScheduleDays(schedule));
    renderPowerGroupClientList(group ? (group.client_ids || []) : []);

    showModal(document.getElementById('power-group-modal'));
}

async function savePowerGroup() {
    const name = document.getElementById('power-group-name').value.trim();
    if (!name) {
        showNotification('Bitte Namen für die Zeitplan-Gruppe eingeben', 'error');
        return;
    }

    const clientIds = Array.from(document.querySelectorAll('#power-group-clients-list input:checked')).map(input => input.value);
    const days = getSelectedPowerGroupDays();
    const payload = {
        name,
        client_ids: clientIds,
        schedule: {
            enabled: document.getElementById('power-group-enabled').checked,
            hibernate_time: document.getElementById('power-group-hibernate-time').value,
            restart_time: document.getElementById('power-group-restart-time').value,
            wake_time: document.getElementById('power-group-wake-time').value,
            days,
            weekdays: days
        }
    };

    const url = currentPowerGroupId ? `/api/power-groups/${currentPowerGroupId}` : '/api/power-groups';
    const method = currentPowerGroupId ? 'PUT' : 'POST';
    try {
        const response = await secureFetch(url, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const result = await readJsonResponse(response);
        if (response.ok && result.success) {
            if (result.group && result.group.id) {
                powerGroups[result.group.id] = result.group;
            }
            showNotification('Zeitplan-Gruppe gespeichert', 'success');
            closeModal();
            await loadPowerGroups();
            renderClients();
        } else {
            showNotification(result.message || 'Zeitplan-Gruppe konnte nicht gespeichert werden', 'error');
        }
    } catch (error) {
        console.error('Error saving power group:', error);
        showNotification('Zeitplan-Gruppe konnte nicht gespeichert werden', 'error');
    }
}

async function readJsonResponse(response) {
    try {
        return await response.json();
    } catch (error) {
        const text = await response.text().catch(() => '');
        return {
            success: false,
            message: text || `HTTP ${response.status}`
        };
    }
}

async function deletePowerGroup(groupId) {
    if (!confirm('Zeitplan-Gruppe wirklich löschen?')) return;
    try {
        const response = await secureFetch(`/api/power-groups/${groupId}`, { method: 'DELETE' });
        if (response.ok) {
            showNotification('Zeitplan-Gruppe gelöscht', 'success');
            await loadPowerGroups();
            renderClients();
        } else {
            showNotification('Zeitplan-Gruppe konnte nicht gelöscht werden', 'error');
        }
    } catch (error) {
        console.error('Error deleting power group:', error);
        showNotification('Zeitplan-Gruppe konnte nicht gelöscht werden', 'error');
    }
}

async function sendPowerAction(clientId, action) {
    try {
        const response = await secureFetch(`/api/client/${clientId}/power`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action })
        });
        const result = await response.json();
        if (response.ok && result.success) {
            showNotification(result.message || 'Befehl gesendet', 'success');
        } else {
            showNotification(result.message || 'Befehl fehlgeschlagen', 'error');
        }
    } catch (error) {
        console.error('Error sending power action:', error);
        showNotification('Befehl fehlgeschlagen', 'error');
    }
}

function hibernateClient(clientId) {
    if (!confirm('Diesen PC jetzt in den Ruhezustand schicken?')) return;
    sendPowerAction(clientId, 'hibernate');
}

function restartClient(clientId) {
    if (!confirm('Diesen PC jetzt neu starten?')) return;
    sendPowerAction(clientId, 'restart');
}

function wakeClient(clientId) {
    sendPowerAction(clientId, 'wake');
}

async function showPowerScheduleModal(clientId) {
    currentPowerClientId = clientId;
    const client = clients[clientId];
    const displayName = client ? (client.custom_name || client.hostname) : clientId;
    const modal = document.getElementById('power-schedule-modal');
    document.getElementById('power-schedule-title').textContent = `${displayName} Zeitplan`;

    await loadPowerSchedules();
    const schedule = powerSchedules[clientId] || {};
    document.getElementById('power-schedule-enabled').checked = schedule.enabled !== false;
    document.getElementById('power-hibernate-time').value = schedule.hibernate_time || '';
    document.getElementById('power-restart-time').value = schedule.restart_time || '';
    document.getElementById('power-wake-time').value = schedule.wake_time || '';
    showModal(modal);
}

async function savePowerSchedule() {
    if (!currentPowerClientId) return;
    try {
        const response = await secureFetch(`/api/client/${currentPowerClientId}/power-schedule`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                enabled: document.getElementById('power-schedule-enabled').checked,
                hibernate_time: document.getElementById('power-hibernate-time').value,
                restart_time: document.getElementById('power-restart-time').value,
                wake_time: document.getElementById('power-wake-time').value
            })
        });
        const result = await response.json();
        if (response.ok && result.success) {
            showNotification('Zeitplan gespeichert', 'success');
            closeModal();
            await loadPowerSchedules();
            renderClients();
        } else {
            showNotification(result.message || 'Zeitplan konnte nicht gespeichert werden', 'error');
        }
    } catch (error) {
        console.error('Error saving power schedule:', error);
        showNotification('Zeitplan konnte nicht gespeichert werden', 'error');
    }
}

async function deletePowerSchedule() {
    if (!currentPowerClientId) return;
    try {
        const response = await secureFetch(`/api/client/${currentPowerClientId}/power-schedule`, {
            method: 'DELETE'
        });
        if (response.ok) {
            showNotification('Zeitplan gelöscht', 'success');
            closeModal();
            await loadPowerSchedules();
            renderClients();
        } else {
            showNotification('Zeitplan konnte nicht gelöscht werden', 'error');
        }
    } catch (error) {
        console.error('Error deleting power schedule:', error);
        showNotification('Zeitplan konnte nicht gelöscht werden', 'error');
    }
}

async function sendGroupPowerAction(groupId, action) {
    try {
        const response = await secureFetch(`/api/groups/${groupId}/power`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action })
        });
        const result = await response.json();
        if (response.ok && result.success) {
            showNotification('Befehl an Gruppe gesendet', 'success');
        } else {
            showNotification(result.message || 'Befehl an Gruppe fehlgeschlagen', 'error');
        }
    } catch (error) {
        console.error('Error sending group power action:', error);
        showNotification('Befehl an Gruppe fehlgeschlagen', 'error');
    }
}

async function loadEmergencySettings() {
    try {
        const response = await secureFetch('/api/emergency');
        emergencySettings = await response.json();
        document.body.classList.toggle('emergency-dashboard-active', emergencySettings.active === true);
    } catch (error) {
        console.error('Error loading emergency settings:', error);
    }
}

async function showEmergencyModal() {
    const modal = document.getElementById('emergency-modal');
    await loadMediaForSelect('emergency-media-select');
    await loadEmergencySettings();
    document.getElementById('emergency-media-select').value = emergencySettings.media_url || '';
    previewEmergencyMedia();
    showModal(modal);
}

function previewEmergencyMedia() {
    const url = document.getElementById('emergency-media-select').value;
    const preview = document.getElementById('emergency-media-preview');
    if (!url) {
        preview.innerHTML = '';
        return;
    }
    const selected = media.find(item => item.url === url);
    preview.innerHTML = buildMediaPreview(url, selected ? selected.type : '');
}

async function saveEmergencySettings() {
    try {
        const response = await secureFetch('/api/emergency', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                media_url: document.getElementById('emergency-media-select').value
            })
        });
        const result = await response.json();
        if (response.ok && result.success) {
            emergencySettings = result.emergency;
            showNotification('Feueralarm-Anzeige gespeichert', 'success');
            closeModal();
        } else {
            showNotification(result.message || 'Feueralarm-Anzeige konnte nicht gespeichert werden', 'error');
        }
    } catch (error) {
        console.error('Error saving emergency settings:', error);
        showNotification('Feueralarm-Anzeige konnte nicht gespeichert werden', 'error');
    }
}

async function activateEmergency() {
    if (!emergencySettings.media_url && document.getElementById('emergency-media-select')) {
        await saveEmergencySettings();
    }
    if (!confirm('Feueralarm-Anzeige wirklich aktivieren?')) return;
    try {
        const response = await secureFetch('/api/emergency/activate', { method: 'POST' });
        const result = await response.json();
        if (response.ok && result.success) {
            emergencySettings = result.emergency;
            document.body.classList.add('emergency-dashboard-active');
            showNotification('Feueralarm-Anzeige aktiviert', 'success');
            closeModal();
            loadClients();
        } else {
            showNotification(result.message || 'Bitte zuerst ein Alarm-Medium einstellen', 'error');
            showEmergencyModal();
        }
    } catch (error) {
        console.error('Error activating emergency:', error);
        showNotification('Feueralarm konnte nicht aktiviert werden', 'error');
    }
}

async function deactivateEmergency() {
    try {
        const response = await secureFetch('/api/emergency/deactivate', { method: 'POST' });
        const result = await response.json();
        if (response.ok && result.success) {
            emergencySettings = result.emergency;
            document.body.classList.remove('emergency-dashboard-active');
            showNotification('Feueralarm-Anzeige deaktiviert', 'success');
            loadClients();
        } else {
            showNotification('Feueralarm konnte nicht deaktiviert werden', 'error');
        }
    } catch (error) {
        console.error('Error deactivating emergency:', error);
        showNotification('Feueralarm konnte nicht deaktiviert werden', 'error');
    }
}

// Client Config Modal
async function showConfigModal(clientId) {
    currentClientId = clientId;
    const client = clients[clientId];
    
    if (!client) return;
    
    const modal = document.getElementById('config-modal');
    const displayName = client.custom_name || client.hostname;
    document.getElementById('config-title').textContent = `${displayName} einstellen`;
    document.getElementById('config-custom-name').value = client.custom_name || '';
    document.getElementById('config-subtitle').value = client.subtitle || '';
    document.getElementById('config-anydesk').value = client.anydesk_id || '';
    
    const config = client.display_config || { type: 'url', content: '', refresh_interval: 60, auto_refresh: true };
    document.getElementById('config-type').value = config.type;
    document.getElementById('config-url').value = config.type === 'url' ? config.content : '';
    document.getElementById('config-refresh').value = config.refresh_interval || 60;
    document.getElementById('config-auto-refresh').checked = config.auto_refresh !== false;
    document.getElementById('media-preview').innerHTML = '';
    
    // Set display URL
    const displayUrl = `${window.location.origin}/display/${encodeURIComponent(clientId)}`;
    document.getElementById('display-url-show').value = displayUrl;
    
    // Load links and media for selection
    await loadLinksForSelect('config-link-select');
    await loadMediaForSelect('config-media-select');
    if (config.type === 'url') {
        document.getElementById('config-link-select').value = config.content || '';
    } else if (config.type === 'media') {
        document.getElementById('config-media-select').value = config.content || '';
        previewSelectedConfigMedia();
    }
    
    // Check if client is in a group
    const isInGroup = client.group_id != null;
    if (isInGroup) {
        const groupName = groups[client.group_id]?.name || 'Unbekannte Gruppe';
        // Disable ONLY display config fields, not name/subtitle/anydesk
        document.getElementById('config-type').disabled = true;
        document.getElementById('config-url').disabled = true;
        document.getElementById('config-link-select').disabled = true;
        document.getElementById('config-media-select').disabled = true;
        document.getElementById('config-refresh').disabled = true;
        document.getElementById('config-auto-refresh').disabled = true;
        
        // Namen, Subtitle und AnyDesk ID bleiben editierbar
        document.getElementById('config-custom-name').disabled = false;
        document.getElementById('config-subtitle').disabled = false;
        document.getElementById('config-anydesk').disabled = false;
        
        // Add info message
        const displayConfigSection = document.querySelector('#config-modal .modal-body');
        const infoDiv = document.createElement('div');
        infoDiv.className = 'group-info-message';
        infoDiv.style.cssText = 'background: #fff3cd; border: 1px solid #ffc107; padding: 12px; border-radius: 8px; margin-bottom: 15px; color: #856404;';
        infoDiv.innerHTML = `
            <strong>Hinweis:</strong> Dieser Client ist Mitglied der Gruppe "${groupName}". 
            Die <strong>Anzeige-Konfiguration</strong> wird von der Gruppe gesteuert.<br>
            <small>Name, Standort und AnyDesk ID können weiterhin individuell angepasst werden.</small>
        `;
        
        // Remove old info if exists
        const oldInfo = document.querySelector('.group-info-message');
        if (oldInfo) oldInfo.remove();
        
        if (displayConfigSection) {
            displayConfigSection.insertBefore(infoDiv, displayConfigSection.firstChild);
        }
    } else {
        // Enable all fields
        document.getElementById('config-type').disabled = false;
        document.getElementById('config-url').disabled = false;
        document.getElementById('config-link-select').disabled = false;
        document.getElementById('config-media-select').disabled = false;
        document.getElementById('config-refresh').disabled = false;
        document.getElementById('config-auto-refresh').disabled = false;
        document.getElementById('config-custom-name').disabled = false;
        document.getElementById('config-subtitle').disabled = false;
        document.getElementById('config-anydesk').disabled = false;
        
        // Remove info message if exists
        const oldInfo = document.querySelector('.group-info-message');
        if (oldInfo) oldInfo.remove();
    }
    
    updateConfigType();
    showModal(modal);
}

function openClientDisplay(clientId) {
    const displayUrl = `${window.location.origin}/display/${encodeURIComponent(clientId)}`;
    window.open(displayUrl, '_blank');
}

async function openClientFullscreen(clientId) {
    try {
        const response = await secureFetch(`/api/client/${encodeURIComponent(clientId)}/open-fullscreen`, {
            method: 'POST'
        });
        const responseText = await response.text();
        let result = {};
        try {
            result = responseText ? JSON.parse(responseText) : {};
        } catch (parseError) {
            result = {
                message: response.status === 404
                    ? 'Server kennt den Vollbild-Befehl noch nicht. Bitte Server neu starten.'
                    : `Unerwartete Server-Antwort (${response.status})`
            };
        }
        if (response.ok && result.success) {
            showNotification(result.message || 'Vollbild-Befehl gesendet', 'success');
        } else {
            showNotification(result.message || 'Vollbild-Befehl fehlgeschlagen', 'error');
        }
    } catch (error) {
        console.error('Error opening client fullscreen:', error);
        showNotification('Vollbild-Befehl fehlgeschlagen', 'error');
    }
}

function copyDisplayURL() {
    const input = document.getElementById('display-url-show');
    input.select();
    document.execCommand('copy');
    showNotification('Display-URL kopiert!', 'success');
}

function openDisplayURL() {
    const url = document.getElementById('display-url-show').value;
    window.open(url, '_blank');
}

function updateConfigType() {
    const type = document.getElementById('config-type').value;
    document.getElementById('config-url-section').style.display = type === 'url' ? 'block' : 'none';
    document.getElementById('config-media-section').style.display = type === 'media' ? 'block' : 'none';
    if (type !== 'media') {
        document.getElementById('media-preview').innerHTML = '';
    } else {
        previewSelectedConfigMedia();
    }
}

function selectLink() {
    const select = document.getElementById('config-link-select');
    const url = select.value;
    if (url) {
        document.getElementById('config-url').value = url;
    }
}

function selectMedia() {
    previewSelectedConfigMedia();
}

function previewSelectedConfigMedia() {
    const select = document.getElementById('config-media-select');
    const url = select.value;
    if (url) {
        const selected = media.find(item => item.url === url);
        document.getElementById('media-preview').innerHTML = buildMediaPreview(url, selected ? selected.type : '');
    } else {
        document.getElementById('media-preview').innerHTML = '';
    }
}

function buildMediaPreview(url, mimeType = '') {
    const cleanUrl = url.split('?')[0].split('#')[0].toLowerCase();
    const safeUrl = escapeHtml(url);
    const ext = cleanUrl.includes('.') ? cleanUrl.split('.').pop() : '';
    const isVideo = mimeType.startsWith('video/') || ['mp4', 'webm', 'ogg', 'mov', 'm4v'].includes(ext);
    const isPdf = mimeType.includes('pdf') || ext === 'pdf';
    const isImage = mimeType.startsWith('image/') || ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'].includes(ext);

    if (isVideo) {
        return `<video src="${safeUrl}" controls muted preload="metadata" style="max-width: 100%; max-height: 260px;"></video>`;
    }
    if (isPdf) {
        return `<iframe src="${safeUrl}" style="width: 100%; height: 260px; border: 0;"></iframe>`;
    }
    if (isImage) {
        return `<img src="${safeUrl}" style="max-width: 100%; max-height: 260px; object-fit: contain;">`;
    }
    return `<div class="media-icon">Datei</div>`;
}

async function saveClientConfig() {
    const type = document.getElementById('config-type').value;
    let content = '';
    
    if (type === 'url') {
        content = document.getElementById('config-url').value;
    } else if (type === 'media') {
        content = document.getElementById('config-media-select').value;
    }
    
    const config = {
        type: type,
        content: content,
        refresh_interval: parseInt(document.getElementById('config-refresh').value),
        auto_refresh: document.getElementById('config-auto-refresh').checked,
        render_mode: 'direct'
    };
    
    const anydeskId = document.getElementById('config-anydesk').value;
    const customName = document.getElementById('config-custom-name').value.trim();
    const subtitle = document.getElementById('config-subtitle').value.trim();
    
    try {
        const response = await secureFetch(`/api/client/${currentClientId}/update`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                anydesk_id: anydeskId,
                custom_name: customName,
                subtitle: subtitle,
                display_config: config
            })
        });
        
        if (response.ok) {
            showNotification('Konfiguration gespeichert', 'success');
            closeModal();
            await refreshScreenshot(currentClientId);
            await loadClients();
        } else {
            showNotification('Fehler beim Speichern', 'error');
        }
    } catch (error) {
        console.error('Error saving config:', error);
        showNotification('Fehler beim Speichern', 'error');
    }
}

// Groups Management
async function loadGroups() {
    try {
        const response = await secureFetch('/api/groups');
        groups = await response.json();
        renderGroups();
    } catch (error) {
        console.error('Error loading groups:', error);
    }
}

function renderGroups() {
    const container = document.getElementById('groups-list');
    
    if (Object.keys(groups).length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Info</div>
                <h3>Keine Gruppen vorhanden</h3>
                <p>Erstellen Sie eine Gruppe, um mehrere Clients gemeinsam zu verwalten</p>
            </div>
        `;
        return;
    }
    
    container.innerHTML = Object.values(groups).map(group => {
        // Get members using client_ids array stored in the group
        const memberIds = group.client_ids || [];
        const memberClients = memberIds.map(id => clients[id]).filter(c => c != null);
        const config = group.display_config || {};
        const refreshText = config.auto_refresh === false
            ? 'Aus'
            : `alle ${config.refresh_interval || 60} Sekunden`;
        
        return `
            <div class="group-card">
                <div class="group-header">
                    <h3>${group.name}</h3>
                    <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
                        <span style="color: var(--text-muted); font-size: 11px; font-weight: 700; text-transform: uppercase;">PC-Steuerung</span>
                        <button class="btn btn-small btn-success" onclick="sendGroupPowerAction('${group.id}', 'wake')">
                            Einschalten
                        </button>
                        <button class="btn btn-small btn-warning" onclick="sendGroupPowerAction('${group.id}', 'restart')">
                            Neustart
                        </button>
                        <button class="btn btn-small btn-danger" onclick="sendGroupPowerAction('${group.id}', 'hibernate')">
                            Ruhezustand
                        </button>
                        <button class="btn btn-small btn-primary" onclick="editGroup('${group.id}')">
                            Bearbeiten
                        </button>
                        <button class="btn btn-small btn-danger" onclick="deleteGroup('${group.id}')">
Löschen
                        </button>
                    </div>
                </div>
                
                <div class="group-members">
                    <strong style="color: var(--text-secondary); font-size: 14px; width: 100%;">
                        Mitglieder (${memberClients.length}):
                    </strong>
                    ${memberClients.length > 0 ? memberClients.map(c => {
                        const displayName = c.custom_name || c.hostname;
                        return `<span class="member-badge">${displayName}</span>`;
                    }).join('') : '<span class="member-badge">Keine Mitglieder</span>'}
                </div>

                <div class="group-live-preview">
                    <div class="config-label">Live-Screenshots:</div>
                    <div class="group-live-grid">
                        ${memberClients.length > 0
                            ? memberClients.map(client => renderScreenshotTile(client, 'wide')).join('')
                            : '<div class="group-empty-note">Keine Screenshots verfügbar</div>'}
                    </div>
                </div>
                
                <div class="group-config">
                    <div class="config-label">Anzeige-Konfiguration:</div>
                    <div class="config-value">
                        Typ: ${config.type === 'url' ? 'URL' : 'Medien'}<br>
                        ${config.content ? `Inhalt: ${config.content.substring(0, 50)}...` : 'Nicht konfiguriert'}<br>
                        Aktualisierung: ${refreshText}
                    </div>
                </div>
            </div>
        `;
    }).join('');
}

async function showCreateGroupModal() {
    const modal = document.getElementById('create-group-modal');
    
    // Load clients for selection
    const clientsList = document.getElementById('group-clients-list');
    clientsList.innerHTML = Object.values(clients).map(client => `
        <div class="checkbox-item">
            <input type="checkbox" id="client-${client.id}" value="${client.id}">
            <label for="client-${client.id}">${client.hostname} (${client.id})</label>
        </div>
    `).join('');
    
    // Load links and media
    await loadLinksForSelect('group-link-select');
    await loadMediaForSelect('group-media-select');
    
    // Reset form
    document.getElementById('group-name').value = '';
    document.getElementById('group-config-type').value = 'url';
    document.getElementById('group-url').value = '';
    document.getElementById('group-refresh').value = '60';
    updateGroupConfigType();
    
    showModal(modal);
}

function updateGroupConfigType() {
    const type = document.getElementById('group-config-type').value;
    document.getElementById('group-url-section').style.display = type === 'url' ? 'block' : 'none';
    document.getElementById('group-media-section').style.display = type === 'media' ? 'block' : 'none';
}

function selectGroupLink() {
    const select = document.getElementById('group-link-select');
    const url = select.value;
    if (url) {
        document.getElementById('group-url').value = url;
    }
}

async function createGroup() {
    const name = document.getElementById('group-name').value.trim();
    if (!name) {
        showNotification('Bitte geben Sie einen Gruppennamen ein', 'error');
        return;
    }
    
    const selectedClients = Array.from(document.querySelectorAll('#group-clients-list input:checked'))
        .map(input => input.value);
    
    const type = document.getElementById('group-config-type').value;
    let content = '';
    
    if (type === 'url') {
        content = document.getElementById('group-url').value;
    } else if (type === 'media') {
        content = document.getElementById('group-media-select').value;
    }
    
    const displayConfig = {
        type: type,
        content: content,
        refresh_interval: parseInt(document.getElementById('group-refresh').value),
        auto_refresh: document.getElementById('group-auto-refresh').checked,
        render_mode: 'direct'
    };
    
    try {
        const response = await secureFetch('/api/groups', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name,
                client_ids: selectedClients,
                display_config: displayConfig
            })
        });
        
        if (response.ok) {
            showNotification('Gruppe erstellt', 'success');
            closeModal();
            loadGroups();
            loadClients();
        } else {
            showNotification('Fehler beim Erstellen der Gruppe', 'error');
        }
    } catch (error) {
        console.error('Error creating group:', error);
        showNotification('Fehler beim Erstellen der Gruppe', 'error');
    }
}

async function deleteGroup(groupId) {
    if (!confirm('Gruppe wirklich löschen?')) return;
    
    try {
        const response = await secureFetch(`/api/groups/${groupId}`, {
            method: 'DELETE'
        });
        
        if (response.ok) {
            showNotification('Gruppe gelöscht', 'success');
            loadGroups();
            loadClients();
        } else {
            showNotification('Fehler beim Löschen', 'error');
        }
    } catch (error) {
        console.error('Error deleting group:', error);
        showNotification('Fehler beim Löschen', 'error');
    }
}

// Media Library
async function loadMedia() {
    try {
        const response = await secureFetch('/api/media');
        media = await response.json();
        renderMedia();
    } catch (error) {
        console.error('Error loading media:', error);
    }
}

function renderMedia() {
    const grid = document.getElementById('media-grid');
    
    if (media.length === 0) {
        grid.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Info</div>
                <h3>Keine Medien vorhanden</h3>
                <p>Laden Sie Bilder, Videos oder PDFs hoch</p>
            </div>
        `;
        return;
    }
    
    grid.innerHTML = media.map(item => {
        const isVideo = item.type && item.type.startsWith('video/');
        const isImage = item.type && item.type.startsWith('image/');
        const isPDF = item.type && item.type.includes('pdf');
        const safeUrl = escapeHtml(item.url);
        const safeFilename = escapeHtml(item.filename);
        
        let previewContent = '';
        if (isImage) {
            previewContent = `<img src="${safeUrl}" alt="${safeFilename}">`;
        } else if (isVideo) {
            previewContent = `<video src="${safeUrl}" controls muted preload="metadata"></video>`;
        } else if (isPDF) {
            previewContent = `<iframe src="${safeUrl}" title="${safeFilename}"></iframe>`;
        } else {
            previewContent = `<div class="media-icon">Datei</div>`;
        }
        
        return `
            <div class="media-item">
                <div class="media-preview">
                    ${previewContent}
                </div>
                <div class="media-info">
                    <div class="media-name" title="${safeFilename}">${safeFilename}</div>
                    <div class="media-meta">${formatDate(item.uploaded)}</div>
                </div>
                <div class="media-actions">
                    <button class="btn btn-small btn-primary" onclick="${escapeHtml(formatJsCall('useMedia', item.url))}">
                        Verwenden
                    </button>
                    <button class="btn btn-small btn-danger" onclick="${escapeHtml(formatJsCall('deleteMedia', item.id))}">
                        Löschen
                    </button>
                </div>
            </div>
        `;
    }).join('');
}

function showUploadMediaModal() {
    const modal = document.getElementById('upload-media-modal');
    document.getElementById('upload-progress').style.display = 'none';
    showModal(modal);
}

async function handleMediaUpload(input) {
    const file = input.files[0];
    if (!file) return;
    
    const formData = new FormData();
    formData.append('file', file);
    
    const progressDiv = document.getElementById('upload-progress');
    const progressBar = document.getElementById('upload-progress-bar');
    const statusText = document.getElementById('upload-status');
    
    progressDiv.style.display = 'block';
    progressBar.style.width = '0%';
    statusText.textContent = 'Hochladen...';
    
    try {
        const xhr = new XMLHttpRequest();
        
        xhr.upload.addEventListener('progress', (e) => {
            if (e.lengthComputable) {
                const percent = (e.loaded / e.total) * 100;
                progressBar.style.width = percent + '%';
                statusText.textContent = `${Math.round(percent)}% hochgeladen`;
            }
        });
        
        xhr.addEventListener('load', () => {
            if (xhr.status === 200) {
                showNotification('Medien erfolgreich hochgeladen', 'success');
                closeModal();
                loadMedia();
            } else {
                showNotification('Fehler beim Hochladen', 'error');
            }
        });
        
        xhr.addEventListener('error', () => {
            showNotification('Fehler beim Hochladen', 'error');
        });
        
        xhr.open('POST', '/api/media/upload');
        if (csrfToken) {
            xhr.setRequestHeader('X-CSRF-Token', csrfToken);
        }
        xhr.send(formData);
        
    } catch (error) {
        console.error('Error uploading media:', error);
        showNotification('Fehler beim Hochladen', 'error');
    }
}

function useMedia(url) {
    // This would typically open a modal to select where to use the media
    showNotification(`Medien-URL: ${url} (zum Kopieren bereit)`, 'info');
    navigator.clipboard.writeText(url);
}

async function deleteMedia(mediaId) {
    if (!confirm('Medien wirklich löschen?')) return;
    
    try {
        const response = await secureFetch(`/api/media/${mediaId}`, {
            method: 'DELETE'
        });
        
        if (response.ok) {
            showNotification('Medien gelöscht', 'success');
            loadMedia();
        } else {
            showNotification('Fehler beim Löschen', 'error');
        }
    } catch (error) {
        console.error('Error deleting media:', error);
        showNotification('Fehler beim Löschen', 'error');
    }
}

async function loadMediaForSelect(selectId) {
    const select = document.getElementById(selectId);
    if (!select) return;
    
    await loadMedia();
    
    select.innerHTML = '<option value="">-- Medien auswählen --</option>' +
        media.map(item => `
            <option value="${item.url}">${item.filename}</option>
        `).join('');
}

// Links Library
async function loadLinks() {
    try {
        const response = await secureFetch('/api/links');
        links = await response.json();
        renderLinks();
    } catch (error) {
        console.error('Error loading links:', error);
    }
}

function renderLinks() {
    const container = document.getElementById('links-list');
    
    if (links.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Info</div>
                <h3>Keine Links vorhanden</h3>
                <p>Fügen Sie häufig verwendete URLs hinzu</p>
            </div>
        `;
        return;
    }
    
    container.innerHTML = links.map(link => `
        <div class="link-item">
            <div class="link-info">
                <div class="link-name">${escapeHtml(link.name)}</div>
                <div class="link-url">${escapeHtml(link.url)}</div>
            </div>
            <div class="link-actions">
                <button class="btn btn-small btn-primary" onclick="${escapeHtml(formatJsCall('useLink', link.url))}">
                    Verwenden
                </button>
                <button class="btn btn-small btn-secondary" onclick="${escapeHtml(`window.open(${JSON.stringify(String(link.url || ''))}, '_blank', 'noopener,noreferrer')`)}">
                    Öffnen
                </button>
                <button class="btn btn-small btn-danger" onclick="${escapeHtml(formatJsCall('deleteLink', link.id))}">
                    Löschen
                </button>
            </div>
        </div>
    `).join('');
}

function showAddLinkModal() {
    const modal = document.getElementById('add-link-modal');
    document.getElementById('link-name').value = '';
    document.getElementById('link-url').value = '';
    showModal(modal);
}

async function addLink() {
    const name = document.getElementById('link-name').value.trim();
    const url = document.getElementById('link-url').value.trim();
    
    if (!url) {
        showNotification('Bitte geben Sie eine URL ein', 'error');
        return;
    }
    
    try {
        const response = await secureFetch('/api/links', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name || url,
                url: url
            })
        });
        
        if (response.ok) {
            showNotification('Link hinzugefügt', 'success');
            closeModal();
            loadLinks();
        } else {
            showNotification('Fehler beim Hinzufügen', 'error');
        }
    } catch (error) {
        console.error('Error adding link:', error);
        showNotification('Fehler beim Hinzufügen', 'error');
    }
}

function useLink(url) {
    showNotification(`Link-URL: ${url} (zum Kopieren bereit)`, 'info');
    navigator.clipboard.writeText(url);
}

async function deleteLink(linkId) {
    if (!confirm('Link wirklich löschen?')) return;
    
    try {
        const response = await secureFetch(`/api/links/${linkId}`, {
            method: 'DELETE'
        });
        
        if (response.ok) {
            showNotification('Link gelöscht', 'success');
            loadLinks();
        } else {
            showNotification('Fehler beim Löschen', 'error');
        }
    } catch (error) {
        console.error('Error deleting link:', error);
        showNotification('Fehler beim Löschen', 'error');
    }
}

async function loadLinksForSelect(selectId) {
    const select = document.getElementById(selectId);
    if (!select) return;
    
    await loadLinks();
    
    select.innerHTML = '<option value="">-- Link auswählen --</option>' +
        links.map(link => `
            <option value="${link.url}">${link.name}</option>
        `).join('');
}

// Activity Timeline
let currentActivityPage = 1;
const activityPerPage = 50;

async function loadActivity(page = 1) {
    try {
        currentActivityPage = page;
        const searchTerm = document.getElementById('search-activity')?.value || '';
        const typeFilter = document.getElementById('activity-type-filter')?.value || '';
        const params = new URLSearchParams({
            page,
            per_page: activityPerPage,
            search: searchTerm,
            type: typeFilter
        });
        const response = await secureFetch(`/api/activity?${params.toString()}`);
        const data = await response.json();
        renderActivity(data);
    } catch (error) {
        console.error('Error loading activity:', error);
    }
}

function renderActivity(data) {
    const timeline = document.getElementById('activity-timeline');
    const activities = data.activities || [];
    
    if (activities.length === 0 && data.page === 1) {
        timeline.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">Info</div>
                <h3>Keine Aktivitäten</h3>
                <p>Aktivitäten werden hier angezeigt</p>
            </div>
        `;
        return;
    }
    
    let html = activities.map(activity => {
        const icon = getActivityIcon(activity.type);
        
        return `
            <div class="activity-item" data-activity-type="${escapeHtml(activity.type)}">
                <div class="activity-icon">${escapeHtml(icon)}</div>
                <div class="activity-content">
                    <div class="activity-type">${escapeHtml(formatActivityType(activity.type))}</div>
                    <div class="activity-details">${escapeHtml(formatActivityDetails(activity))}</div>
                    <div class="activity-time">${formatDate(activity.timestamp)}</div>
                </div>
            </div>
        `;
    }).join('');
    
    // Add pagination controls if more than one page
    if (data.total_pages > 1) {
        html += `
            <div class="pagination" style="display: flex; justify-content: center; gap: 10px; margin-top: 20px; padding: 20px;">
                <button class="btn btn-small" 
                        onclick="loadActivity(${data.page - 1})" 
                        ${data.page === 1 ? 'disabled' : ''}>
                    Vorherige
                </button>
                <span style="padding: 8px 16px; background: var(--card-bg); border-radius: 8px;">
                    Seite ${data.page} von ${data.total_pages} (${data.total} gesamt)
                </span>
                <button class="btn btn-small" 
                        onclick="loadActivity(${data.page + 1})" 
                        ${data.page === data.total_pages ? 'disabled' : ''}>
                    Nächste
                </button>
            </div>
        `;
    }
    
    timeline.innerHTML = html;
}

function getActivityIcon(type) {
    const icons = {
        'client_registered': 'PC',
        'client_deleted': 'DEL',
        'client_online': 'ON',
        'client_offline': 'OFF',
        'heartbeat_requested': 'PING',
        'heartbeats_requested': 'PING',
        'heartbeat_unreachable': 'WARN',
        'config_changed': 'CFG',
        'group_created': 'GRP',
        'group_deleted': 'DEL',
        'group_config_changed': 'CFG',
        'group_changed': 'GRP',
        'media_uploaded': 'UP',
        'media_deleted': 'DEL',
        'link_added': 'URL',
        'link_deleted': 'DEL',
        'screenshot_updated': 'IMG',
        'screenshot_requested': 'IMG',
        'display_fullscreen_requested': 'FULL',
        'power_hibernate_requested': 'SLP',
        'power_wake_requested': 'WOL',
        'power_restart_requested': 'RST',
        'power_schedule_saved': 'TIME',
        'power_schedule_deleted': 'TIME',
        'power_schedule_hibernate': 'SLP',
        'power_schedule_restart': 'RST',
        'power_schedule_wake': 'WOL',
        'group_power_hibernate': 'SLP',
        'group_power_wake': 'WOL',
        'group_power_restart': 'RST'
        ,
        'power_group_created': 'PWR',
        'power_group_updated': 'PWR',
        'power_group_deleted': 'DEL',
        'power_group_schedule_hibernate': 'SLP',
        'power_group_schedule_restart': 'RST',
        'power_group_schedule_wake': 'Einschalten'
    };
    return icons[type] || 'LOG';
}

function formatActivityType(type) {
    const types = {
        'client_registered': 'Neuer Monitor verbunden',
        'client_deleted': 'Monitor entfernt',
        'client_online': 'Monitor wieder online',
        'client_offline': 'Monitor offline',
        'heartbeat_requested': 'Verbindung geprüft',
        'heartbeats_requested': 'Alle Monitore geprüft',
        'heartbeat_unreachable': 'Monitor nicht erreichbar',
        'config_changed': 'Anzeige geändert',
        'group_created': 'Gruppe erstellt',
        'group_deleted': 'Gruppe gelöscht',
        'group_config_changed': 'Gruppenanzeige geändert',
        'group_changed': 'Monitor-Gruppe geändert',
        'media_uploaded': 'Datei hochgeladen',
        'media_deleted': 'Datei gelöscht',
        'link_added': 'Link hinzugefügt',
        'link_deleted': 'Link gelöscht',
        'screenshot_updated': 'Bild vom Monitor empfangen',
        'screenshot_requested': 'Neues Bild angefordert',
        'screenshots_requested': 'Bilder von allen angefordert',
        'display_fullscreen_requested': 'Anzeige in Vollbild geöffnet',
        'power_hibernate_requested': 'Ruhezustand gesendet',
        'power_restart_requested': 'Neustart gesendet',
        'power_wake_requested': 'Einschalten gesendet',
        'power_schedule_saved': 'Zeitplan gespeichert',
        'power_schedule_deleted': 'Zeitplan gelöscht',
        'power_schedule_hibernate': 'Geplanter Ruhezustand',
        'power_schedule_restart': 'Geplanter Neustart',
        'power_schedule_wake': 'Geplantes Einschalten',
        'group_power_hibernate': 'Gruppe in Ruhezustand geschickt',
        'group_power_restart': 'Gruppe neu gestartet',
        'group_power_wake': 'Gruppe eingeschaltet'
        ,
        'power_group_created': 'Zeitplan-Gruppe erstellt',
        'power_group_updated': 'Zeitplan-Gruppe aktualisiert',
        'power_group_deleted': 'Zeitplan-Gruppe gelöscht',
        'power_group_schedule_hibernate': 'Zeitplan-Gruppe Ruhezustand',
        'power_group_schedule_restart': 'Zeitplan-Gruppe Neustart',
        'power_group_schedule_wake': 'Zeitplan-Gruppe Einschalten',
        'emergency_config_saved': 'Alarm-Anzeige gespeichert',
        'emergency_activated': 'Alarm aktiviert',
        'emergency_deactivated': 'Alarm beendet'
    };
    return types[type] || type.replaceAll('_', ' ');
}

function formatActivityDetails(activity) {
    const details = activity.details || '';
    const clientSuffix = activity.client_id ? ` Client: ${activity.client_id}` : '';
    const technicalByType = {
        'client_registered': 'Technisch: Der Client hat sich per /api/client/register am Server registriert.',
        'client_online': 'Technisch: Der Server hat wieder einen aktuellen Heartbeat vom Client erhalten.',
        'client_offline': 'Technisch: Der letzte Kontakt liegt länger als 60 Minuten zurück.',
        'heartbeat_requested': 'Technisch: Der Server hat per WebSocket eine heartbeat_request an den Client gesendet.',
        'heartbeats_requested': 'Technisch: Der Server hat heartbeat_request an alle registrierten Clients gesendet.',
        'heartbeat_unreachable': 'Technisch: Nach 20 Sekunden kam keine neue Registrierung/Heartbeat-Antwort zurück.',
        'screenshot_requested': 'Technisch: Der Server hat per WebSocket eine screenshot_request an den Client gesendet.',
        'screenshots_requested': 'Technisch: Der Server hat screenshot_request an alle registrierten Clients gesendet.',
        'screenshot_updated': 'Technisch: Der Client hat einen Screenshot als PNG hochgeladen.',
        'display_fullscreen_requested': 'Technisch: Der Server hat per WebSocket display_command/open_fullscreen gesendet.',
        'config_changed': 'Technisch: Die display_config wurde gespeichert und per config_update verteilt.',
        'group_config_changed': 'Technisch: Die display_config der Gruppe wurde gespeichert und verteilt.',
        'power_hibernate_requested': 'Technisch: Der Server hat power_command/hibernate an den Client gesendet.',
        'power_restart_requested': 'Technisch: Der Server hat power_command/restart an den Client gesendet.',
        'power_wake_requested': 'Technisch: Der Server hat ein Wake-on-LAN Magic Packet gesendet.'
    };
    return technicalByType[activity.type]
        ? `${technicalByType[activity.type]}${clientSuffix}`
        : details;
}

// Modal Management
function showModal(modal) {
    document.getElementById('modal-overlay').classList.add('active');
    modal.classList.add('active');
}

function closeModal() {
    document.getElementById('modal-overlay').classList.remove('active');
    document.querySelectorAll('.modal').forEach(modal => {
        modal.classList.remove('active');
    });
}

// Notifications
function getNotificationContainer() {
    let container = document.getElementById('notification-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'notification-container';
        document.body.appendChild(container);
    }
    return container;
}

function showNotification(message, type = 'info', options = {}) {
    const container = getNotificationContainer();
    const notification = document.createElement('div');
    const notificationId = options.id || `notification-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    notification.id = notificationId;
    notification.className = `notification notification-${type}`;
    notification.style.borderLeftColor = type === 'success'
        ? 'var(--success)'
        : type === 'error'
            ? 'var(--danger)'
            : 'var(--accent)';
    notification.textContent = message;
    
    container.appendChild(notification);

    if (options.autoHide !== false) {
        setTimeout(() => dismissNotification(notificationId), options.duration || 3000);
    }

    return notification;
}

function dismissNotification(notificationOrId) {
    const notification = typeof notificationOrId === 'string'
        ? document.getElementById(notificationOrId)
        : notificationOrId;
    if (!notification || notification.dataset.closing === 'true') return;
    notification.dataset.closing = 'true';
    notification.style.animation = 'slideOutRight 0.3s';
    setTimeout(() => notification.remove(), 300);
}

// Add CSS for notifications
const style = document.createElement('style');
style.textContent = `
    #notification-container {
        position: fixed;
        top: 20px;
        right: 20px;
        z-index: 10000;
        display: flex;
        flex-direction: column;
        align-items: flex-end;
        gap: 10px;
        width: min(400px, calc(100vw - 40px));
        pointer-events: none;
    }

    .notification {
        width: 100%;
        background: var(--bg-primary);
        color: var(--text-primary);
        padding: 16px 24px;
        border-radius: 8px;
        box-shadow: 0 4px 12px var(--shadow-lg);
        border-left: 4px solid var(--accent);
        animation: slideInRight 0.3s;
        pointer-events: auto;
        overflow-wrap: anywhere;
    }

    @keyframes slideInRight {
        from {
            transform: translateX(400px);
            opacity: 0;
        }
        to {
            transform: translateX(0);
            opacity: 1;
        }
    }
    
    @keyframes slideOutRight {
        from {
            transform: translateX(0);
            opacity: 1;
        }
        to {
            transform: translateX(400px);
            opacity: 0;
        }
    }
`;
document.head.appendChild(style);


// Update Stats Display
function updateStats(online, offline, total) {
    document.getElementById('stats-online').textContent = online;
    document.getElementById('stats-offline').textContent = offline;
    document.getElementById('stats-total').textContent = total;
}

// Search/Filter Functions
function filterClients() {
    const searchTerm = document.getElementById('search-clients').value.toLowerCase();
    const clientCards = document.querySelectorAll('.client-card');
    
    clientCards.forEach(card => {
        const hostname = (card.getAttribute('data-hostname') || '').toLowerCase();
        const customName = (card.getAttribute('data-custom-name') || '').toLowerCase();
        const subtitle = (card.getAttribute('data-subtitle') || '').toLowerCase();
        const clientId = (card.getAttribute('data-client-id') || '').toLowerCase();
        
        const matches = hostname.includes(searchTerm) || 
                       customName.includes(searchTerm) || 
                       subtitle.includes(searchTerm) ||
                       clientId.includes(searchTerm);
        
        card.style.display = matches ? '' : 'none';
    });
}

function filterGroups() {
    const searchTerm = document.getElementById('search-groups').value.toLowerCase();
    const groupCards = document.querySelectorAll('.group-card');
    
    groupCards.forEach(card => {
        const text = card.textContent.toLowerCase();
        card.style.display = text.includes(searchTerm) ? '' : 'none';
    });
}

function filterMedia() {
    const searchTerm = document.getElementById('search-media').value.toLowerCase();
    const mediaItems = document.querySelectorAll('.media-item');
    
    mediaItems.forEach(item => {
        const text = item.textContent.toLowerCase();
        item.style.display = text.includes(searchTerm) ? '' : 'none';
    });
}

function filterLinks() {
    const searchTerm = document.getElementById('search-links').value.toLowerCase();
    const linkItems = document.querySelectorAll('.link-item');
    
    linkItems.forEach(item => {
        const text = item.textContent.toLowerCase();
        item.style.display = text.includes(searchTerm) ? '' : 'none';
    });
}

function filterPowerGroups() {
    const searchTerm = document.getElementById('search-power-groups').value.toLowerCase();
    const groupCards = document.querySelectorAll('#power-groups-list .group-card');

    groupCards.forEach(card => {
        const text = card.textContent.toLowerCase();
        card.style.display = text.includes(searchTerm) ? '' : 'none';
    });
}

function filterActivity() {
    loadActivity(1);
}

// Edit Group Function
async function editGroup(groupId) {
    currentGroupId = groupId;
    const group = groups[groupId];
    
    if (!group) return;
    
    const modal = document.getElementById('create-group-modal');
    
    // Set modal title
    document.querySelector('#create-group-modal .modal-header h3').textContent = 'Gruppe bearbeiten';
    
    // Load current values
    document.getElementById('group-name').value = group.name;
    
    // Load clients for selection
    const clientsList = document.getElementById('group-clients-list');
    clientsList.innerHTML = Object.values(clients).map(client => {
        const isInGroup = group.client_ids && group.client_ids.includes(client.id);
        const displayName = client.custom_name || client.hostname;
        return `
            <div class="checkbox-item">
                <input type="checkbox" id="client-${client.id}" value="${client.id}" ${isInGroup ? 'checked' : ''}>
                <label for="client-${client.id}">${displayName} (${client.id})</label>
            </div>
        `;
    }).join('');
    
    // Load config
    const config = group.display_config || { type: 'url', content: '', refresh_interval: 60, auto_refresh: true };
    document.getElementById('group-config-type').value = config.type;
    document.getElementById('group-url').value = config.type === 'url' ? config.content : '';
    document.getElementById('group-refresh').value = config.refresh_interval || 60;
    document.getElementById('group-auto-refresh').checked = config.auto_refresh !== false;
    
    // Load links and media
    await loadLinksForSelect('group-link-select');
    await loadMediaForSelect('group-media-select');
    
    if (config.type === 'media') {
        document.getElementById('group-media-select').value = config.content;
    }
    
    updateGroupConfigType();
    
    // Change button to update
    const actionButton = document.querySelector('#create-group-modal .btn-primary');
    actionButton.textContent = 'Aktualisieren';
    actionButton.onclick = updateGroup;
    
    showModal(modal);
}

async function updateGroup() {
    const name = document.getElementById('group-name').value.trim();
    if (!name) {
        showNotification('Bitte geben Sie einen Gruppennamen ein', 'error');
        return;
    }
    
    const selectedClients = Array.from(document.querySelectorAll('#group-clients-list input:checked'))
        .map(input => input.value);
    
    const type = document.getElementById('group-config-type').value;
    let content = '';
    
    if (type === 'url') {
        content = document.getElementById('group-url').value;
    } else if (type === 'media') {
        content = document.getElementById('group-media-select').value;
    }
    
    const displayConfig = {
        type: type,
        content: content,
        refresh_interval: parseInt(document.getElementById('group-refresh').value),
        auto_refresh: document.getElementById('group-auto-refresh').checked,
        render_mode: 'direct'
    };
    
    try {
        const response = await secureFetch(`/api/groups/${currentGroupId}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name,
                client_ids: selectedClients,
                display_config: displayConfig
            })
        });
        
        if (response.ok) {
            showNotification('Gruppe aktualisiert', 'success');
            closeModal();
            
            // Reset modal for next use
            document.querySelector('#create-group-modal .modal-header h3').textContent = 'Neue Gruppe erstellen';
            const actionButton = document.querySelector('#create-group-modal .btn-primary');
            actionButton.textContent = 'Erstellen';
            actionButton.onclick = createGroup;
            
            loadGroups();
            loadClients();
        } else {
            showNotification('Fehler beim Aktualisieren der Gruppe', 'error');
        }
    } catch (error) {
        console.error('Error updating group:', error);
        showNotification('Fehler beim Aktualisieren der Gruppe', 'error');
    }
}







