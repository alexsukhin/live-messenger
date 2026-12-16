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
        const summary = element("p", "", `${row.sender} to ${row.recipient}, ${formatTime(row.timestamp)}`);
        summary.append(element("span", "", `${row.cipher}, ${row.size} bytes`));
        item.append(summary, element("code", "", row.content));
        return item;
    }));
    const area = stored.parentElement;
    area.scrollTop = area.scrollHeight;
}

//Moves a bubble from one person to the other. It shows the words over their columns, and the real
//ciphertext over the server's. On a phone there is one column, so it moves along the tabs instead.
async function crossOver(message, content, senderSide, whenStored) {
    const bubbles = document.querySelectorAll(`#${senderSide} .mine .bubble`);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches || document.hidden;
    if (still || !bubbles.length) return whenStored();

    const phone = matchMedia("(max-width: 760px)").matches;
    const receiverSide = senderSide === "alice" ? "bob" : "alice";
    const box = selector => document.querySelector(selector).getBoundingClientRect();
    const server = box(phone ? "[data-show=server]" : "#server");
    const from = phone ? box(`[data-show=${senderSide}]`) : bubbles[bubbles.length - 1].getBoundingClientRect();
    const width = phone ? from.width : Math.min(from.width, 300);
    const height = phone ? from.height : Math.min(from.height, 120);

    let end = phone ? box(`[data-show=${receiverSide}]`) : null;
    if (!phone) {
        const thread = box(`#${receiverSide} [data-role=thread]`);
        end = {left: thread.left, top: box(`#${receiverSide} .scroll`).bottom - height - 20};
    }

    const words = bubbles[bubbles.length - 1].textContent;
    const cipher = message.content ?? message.IV.repeat(4);
    const strips = [[0, server.left, words], [server.left, server.right, cipher], [server.right, innerWidth, words]];
    //Without the right password, it stays scrambled on the far side
    if (!content) strips[senderSide === "alice" ? 2 : 0][2] = cipher;
    const animations = strips.map(([left, right, text], index) => {
        const strip = element("div", "crossing");
        const bubble = element("div", index === 1 ? "bubble cipher" : "bubble", text);
        Object.assign(strip.style, {left: `${left}px`, width: `${right - left}px`});
        Object.assign(bubble.style, {width: `${width}px`, height: `${height}px`});
        strip.append(bubble);
        document.body.append(strip);
        return bubble.animate([
            {transform: `translate(${from.left - left}px, ${from.top}px)`},
            {transform: `translate(${end.left - left}px, ${end.top}px)`},
        ], {duration: 1000, easing: "cubic-bezier(.5, 0, .4, 1)", fill: "forwards"});
    });
    setTimeout(whenStored, 500);
    await Promise.race([animations[0].finished, new Promise(resolve => setTimeout(resolve, 1500))]);
    document.querySelectorAll(".crossing").forEach(strip => strip.remove());
}

async function start() {
    const {users, expiresAt} = await api("/demo/start", {method: "POST"});
    const clients = users.map(user => new ChatClient({
        userID: user.userID, token: user.token, keyStore: new MemoryKeyStore()}));
    await Promise.all(clients.map(client => client.start()));
    //Alice and Bob have already agreed on an XOR password, so a visitor only has to switch
    await Promise.all(clients.map((client, index) =>
        client.addPassword(users[1 - index].userID, page.dataset.password)));

    for (const [index, client] of clients.entries()) {
        const view = new ChatView(document.getElementById(index ? "bob" : "alice"), client,
            {maxFileBytes: Number(page.dataset.maxFileBytes), readyPassword: page.dataset.password});
        await view.open(users[1 - index]);
        view.beforeShowing = (message, content) =>
            crossOver(message, content, index ? "alice" : "bob", () => showStored(users[0].token));
    }

    message.textContent = `This chat deletes itself at ${formatTime(expiresAt)}.`;
    setTimeout(() => {
        clients.forEach(client => client.socket.disconnect());
        message.textContent = "This chat has been deleted. ";
        const again = element("button", "link", "Start another");
        again.onclick = () => location.reload();
        message.append(again);
        stored.replaceChildren();
        page.querySelectorAll("textarea, button:not([data-show], .link), input").forEach(control => { control.disabled = true; });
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
