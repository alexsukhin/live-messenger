const csrfToken = document.querySelector("meta[name=csrf-token]").content;

//Calls a JSON route. Demo users send their token, everyone else is known by their login cookie.
export async function api(path, {method = "GET", body, token} = {}) {
    const headers = {"X-CSRFToken": csrfToken};
    if (token) headers["X-Demo-Token"] = token;
    if (body) headers["Content-Type"] = "application/json";

    const response = await fetch(path, {method, headers, body: body && JSON.stringify(body)})
        .catch(() => { throw new Error("No connection."); });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401 && !token) location.href = "/login";
    if (!response.ok) throw new Error(data.error || "Something went wrong. Try again.");
    return data;
}

export function arrayBuffertoBase64(buffer) {
    let binary = "";
    for (const byte of new Uint8Array(buffer)) binary += String.fromCharCode(byte);
    return btoa(binary);
}

export function Base64toArrayBuffer(base64String) {
    return Uint8Array.from(atob(base64String), character => character.charCodeAt(0)).buffer;
}

export function formatTime(seconds) {
    return new Date(seconds * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}

export function formatDay(seconds) {
    const date = new Date(seconds * 1000);
    const daysAgo = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86400000);
    if (daysAgo === 0) return "Today";
    if (daysAgo === 1) return "Yesterday";
    return date.toLocaleDateString([], {day: "numeric", month: "long", year: "numeric"});
}

//A coloured circle with someone's initials. The same person always gets the same colour.
export function initials({userID, firstName, lastName}) {
    const circle = element("span", `initials colour-${userID % 5}`, firstName[0] + lastName[0]);
    circle.setAttribute("aria-hidden", "true");
    return circle;
}

//Creates an element. Text is always set as text, never as HTML.
export function element(tag, className = "", text = "") {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}
