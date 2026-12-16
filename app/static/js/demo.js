//Runs two real clients on one page, and shows what the server stored between them.
import {api, element, formatTime} from "./functions.js";
import {MemoryKeyStore} from "./indexeddb.js";
import {ChatClient, ChatView} from "./chat.js";

const page = document.getElementById("demo");
const stored = document.getElementById("stored");
const message = document.getElementById("demo-message");

async function showStored(token) {
    const {messages} = await api("/demo/server-view", {token});
    document.getElementById("nothing-stored").hidden = messages.length > 0;
    stored.replaceChildren(...messages.map(row => {
        const item = element("li");
        item.append(
            element("p", "", `${row.sender} to ${row.recipient}, ${formatTime(row.timestamp)}, ${row.size} bytes`),
            element("code", "", row.content));
        return item;
    }));
    stored.lastElementChild?.scrollIntoView({block: "nearest"});
}

async function start() {
    const {users, expiresAt} = await api("/demo/start", {method: "POST"});
    const clients = users.map(user => new ChatClient({
        userID: user.userID, token: user.token, keyStore: new MemoryKeyStore()}));
    await Promise.all(clients.map(client => client.start()));

    for (const [index, client] of clients.entries()) {
        const view = new ChatView(document.getElementById(index ? "bob" : "alice"), client,
            {maxFileBytes: Number(page.dataset.maxFileBytes)});
        await view.open(users[1 - index]);
        client.addEventListener("sent", () => showStored(users[0].token));
    }

    message.textContent = `This chat deletes itself at ${formatTime(expiresAt)}.`;
    setTimeout(() => {
        clients.forEach(client => client.socket.disconnect());
        message.textContent = "This chat has been deleted. ";
        const again = element("button", "link", "Start another");
        again.onclick = () => location.reload();
        message.append(again);
        stored.replaceChildren();
        page.querySelectorAll("textarea, .composer button, input").forEach(control => { control.disabled = true; });
    }, expiresAt * 1000 - Date.now());
}

//On a phone there is room for one column at a time
document.querySelectorAll("[data-show]").forEach(button => {
    button.onclick = () => {
        page.dataset.showing = button.dataset.show;
        document.querySelectorAll("[data-show]").forEach(other => {
            other.setAttribute("aria-pressed", other === button);
        });
    };
});

start().catch(error => { message.textContent = error.message; });
