const csrfToken = document.querySelector("meta[name=csrf-token]").content;

//The server did not answer, or is still waking up, so trying again may work
export class ConnectionError extends Error {}

export const wait = ms => new Promise(resolve => { setTimeout(resolve, ms); });

export function connectionNotice() {
    return navigator.onLine === false
        ? "You are offline. This page will carry on by itself when you are back."
        : "The server is waking up, which takes about a minute. This page will carry on by itself.";
}

//Reading keeps trying until the server answers. So does anything marked as safe to repeat.
export async function api(path, {repeat = false, ...options} = {}) {
    for (;;) {
        try {
            return await callOnce(path, options);
        } catch (error) {
            if (!(error instanceof ConnectionError) || (options.method && !repeat)) throw error;
            await wait(3000);
        }
    }
}

//Calls a JSON route. Demo users send their token, everyone else is known by their login cookie.
async function callOnce(path, {method = "GET", body, token} = {}) {
    const headers = {"X-CSRFToken": csrfToken};
    if (token) headers["X-Demo-Token"] = token;
    if (body) headers["Content-Type"] = "application/json";

    const response = await fetch(path, {method, headers, body: body && JSON.stringify(body)})
        .catch(() => { throw new ConnectionError("No connection."); });
    //While the server sleeps, the host may answer for it with a page of its own
    const data = await response.json().catch(() => ({retry: response.ok || response.status >= 502}));
    if (response.status === 401 && !token) location.href = "/login";
    if (data?.retry) throw new ConnectionError("The server is not ready.");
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
