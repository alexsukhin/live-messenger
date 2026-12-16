//Runs two real clients on one page, and shows what the server stored between them.
import {api, arrayBuffertoBase64, Base64toArrayBuffer, connectionNotice, element, formatTime} from "./functions.js";
import {MemoryKeyStore} from "./indexeddb.js";
import {ChangedMessageError, ChatClient, ChatView} from "./chat.js";
import {changeOneCharacter} from "./attack.js";

const page = document.getElementById("demo");
const stored = document.getElementById("stored");
const message = document.getElementById("demo-message");

//Four optional steps. Each one is ticked off by doing it, in any order.
const guide = {
    steps: [
        ["send", "Send a message as Alice or Bob."],
        ["open", "On the server, open the message to see its parts."],
        ["switch", "Switch Alice or Bob to XOR and send another."],
        ["attack", "On the server, change an AES message and an XOR message."],
    ],
    done: new Set(),
    changed: new Set(),

    show() {
        const index = this.steps.findIndex(([name]) => !this.done.has(name));
        const finished = index === -1;
        const ending = this.changed.size === 2 ? "AES refused the change and XOR let it through." : "Carry on as you like.";
        document.getElementById("guide-step").textContent = finished
            ? `That's all the steps. ${ending}` : `Try this, ${index + 1} of 4: ${this.steps[index][1]}`;
        document.getElementById("guide-skip").hidden = finished;
    },

    finish(name) {
        this.done.add(name);
        this.show();
    },

    start() {
        document.getElementById("guide-skip").onclick = () =>
            this.finish(this.steps.find(([name]) => !this.done.has(name))[0]);
        document.getElementById("guide-hide").onclick = () => { document.getElementById("guide").hidden = true; };
        document.getElementById("guide").hidden = false;
        this.show();
    },
};

function showSide(side) {
    page.dataset.showing = side;
    document.querySelectorAll("[data-show]").forEach(button => {
        button.setAttribute("aria-pressed", button.dataset.show === side);
    });
}

//One message as the server has it, with its parts in plain words and a way to change it
class StoredMessage {

    constructor(row, people) {
        this.row = row;
        this.recipient = people.find(({user}) => user.firstName === row.recipient);
        this.node = element("li");

        const summary = element("summary");
        const title = element("span", "stored-title", `${row.sender} to ${row.recipient}, ${formatTime(row.timestamp)}`);
        title.append(element("span", "", `${row.cipher}, ${row.size} bytes`));
        this.preview = element("code");
        summary.append(title, this.preview);

        const details = element("details");
        details.append(summary, this.parts());
        details.ontoggle = () => { if (details.open) guide.finish("open"); };
        this.node.append(details);
        this.showContent(row.content);
    }

    parts() {
        const {row} = this;
        const XOR = row.cipher === "XOR";
        const list = element("dl");
        const add = (name, text, value = "") => {
            const description = element("dd", "", text);
            if (value) description.append(element("code", "", value));
            list.append(element("dt", "", name), description);
        };
        add("Cipher", XOR ? "XOR in CBC mode, the one Alex wrote. Not secure." : "AES-GCM, the default.");
        add("IV", "Random, and not secret. It makes the same words look different every time.", row.IV);
        if (XOR) add("Salt", "Random, and not secret. Mixed with the password to make this message's key.", row.salt);
        add("Scrambled text", {
            AES: "What was written, then 16 bytes that show if anything was changed.",
            XOR: "32 bytes that check the password, then what was written. Nothing shows if it was changed.",
        }[row.cipher]);
        add("Size", `${row.size} bytes. It gives away roughly how long the message is.`);

        const body = element("div", "parts");
        body.append(list);
        if (row.dataFormat === "text") {
            this.button = element("button", "", "Change it and pass it on");
            this.button.onclick = () => this.attack();
            this.result = element("p", "result");
            this.result.setAttribute("role", "status");
            body.append(element("h3", "", "Play the attacker"),
                element("p", "", "You run the server, without the key or the password. You can still change a character."),
                this.button, this.result);
        }
        return body;
    }

    //Marks what is different from the message that was sent
    showContent(content) {
        this.preview.replaceChildren();
        const shown = content.slice(0, 600);
        for (let i = 0; i < shown.length; i++) {
            const changed = content[i] !== this.row.content[i];
            const last = this.preview.lastChild;
            if (last && (last.nodeName === "MARK") === changed) last.textContent += shown[i];
            else this.preview.append(changed ? element("mark", "", shown[i]) : shown[i]);
        }
    }

    async attack() {
        const {row, recipient} = this;
        const {client, view, user} = recipient;
        this.button.disabled = true;
        this.result.textContent = "";
        try {
            //Always the first character of the message as it was sent, so a second go cannot undo the first
            const changed = arrayBuffertoBase64(
                changeOneCharacter(Base64toArrayBuffer(row.content), row.cipher, 0));
            await client.api("/demo/tamper", {method: "POST", body: {messageID: row.messageID, content: changed}});
            this.showContent(changed);

            //The recipient's browser fetches the chat again, and opens or refuses what it gets as it always does
            await view.open(view.contact);
            this.result.textContent = `${user.firstName}'s browser ${view.outcomes.get(row.messageID)}`;
            const look = element("button", "link look", `See ${user.firstName}'s side`);
            look.onclick = () => showSide(user.firstName.toLowerCase());
            this.result.append(" ", look);
            this.result.scrollIntoView({block: "nearest"});

            guide.changed.add(row.cipher);
            if (guide.changed.size === 2) guide.finish("attack");
        } catch (error) {
            this.result.textContent = error.message;
        }
        this.button.disabled = false;
    }
}

//Keeps what each person's browser made of every message, to report it beside the stored one
class DemoView extends ChatView {
    outcomes = new Map();

    async load(contact) {
        await super.load(contact);
        this.scrollDown();
    }

    opened(message, content, error) {
        this.outcomes.set(message.messageID,
            content?.text !== undefined ? `opened it with no warning: \u201c${content.text}\u201d`
                : error instanceof ChangedMessageError ? "refused it. AES-GCM noticed the change."
                    : "could not open it.");
    }
}

const storedMessages = new Map();

async function showStored(people) {
    const {messages} = await api("/demo/server-view", {token: people[0].user.token});
    document.getElementById("nothing-stored").hidden = messages.length > 0;
    for (const row of messages) {
        if (storedMessages.has(row.messageID)) continue;
        const message = new StoredMessage(row, people);
        storedMessages.set(row.messageID, message);
        stored.append(message.node);
        guide.finish("send");
        if (row.cipher === "XOR") guide.finish("switch");
        const area = stored.parentElement;
        area.scrollTop = area.scrollHeight;
    }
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
    const slow = setTimeout(() => { message.textContent = connectionNotice(); }, 4000);
    const {users, expiresAt} = await api("/demo/start", {method: "POST", repeat: true});
    const clients = users.map(user => new ChatClient({
        userID: user.userID, token: user.token, keyStore: new MemoryKeyStore()}));
    await Promise.all(clients.map(client => client.start()));
    //Alice and Bob have already agreed on an XOR password, so a visitor only has to switch
    await Promise.all(clients.map((client, index) =>
        client.addPassword(users[1 - index].userID, page.dataset.password)));

    const people = [];
    for (const [index, client] of clients.entries()) {
        const view = new DemoView(document.getElementById(index ? "bob" : "alice"), client,
            {maxFileBytes: Number(page.dataset.maxFileBytes), readyPassword: page.dataset.password});
        people.push({user: users[index], client, view});
        await view.open(users[1 - index]);
        view.beforeShowing = (message, content) =>
            crossOver(message, content, index ? "alice" : "bob", () => showStored(people));
    }

    clearTimeout(slow);
    guide.start();
    message.textContent = `This chat deletes itself at ${formatTime(expiresAt)}.`;
    setTimeout(() => {
        clients.forEach(client => client.socket.disconnect());
        //Any visit after this time makes the server delete the rows, so this one does
        fetch("/demo").catch(() => {});
        message.textContent = "This chat has been deleted. ";
        const again = element("button", "link", "Start another");
        again.onclick = () => location.reload();
        message.append(again);
        stored.replaceChildren();
        document.getElementById("guide").hidden = true;
        page.querySelectorAll("textarea, button:not([data-show], .link), input").forEach(control => { control.disabled = true; });
    }, (expiresAt + 1) * 1000 - Date.now());
}

//On a phone there is room for one column at a time
document.querySelectorAll("[data-show]").forEach(button => {
    button.onclick = () => showSide(button.dataset.show);
});

start().catch(error => { message.textContent = error.message; });
