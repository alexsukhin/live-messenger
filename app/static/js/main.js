//The dashboard: the list of chats beside the open one.
import {connectionNotice, element, initials, formatDay, formatTime} from "./functions.js";
import {BrowserKeyStore} from "./indexeddb.js";
import {ChatClient, ChatView} from "./chat.js";

const page = document.getElementById("dashboard");
const list = document.getElementById("chat-list");
const userID = Number(page.dataset.userId);

const client = new ChatClient({userID, keyStore: new BrowserKeyStore(userID)});
const view = new ChatView(page, client, {maxFileBytes: Number(page.dataset.maxFileBytes)});
let chatUsers = [];

const openID = () => Number(location.hash.slice(1));

async function updateChatList() {
    chatUsers = await client.api("/get-chat-users");
    document.getElementById("no-chats").hidden = chatUsers.length > 0;

    list.replaceChildren(...chatUsers.map(user => {
        const item = element("li");
        const link = element("a");
        link.href = `#${user.userID}`;
        if (user.userID === openID()) link.setAttribute("aria-current", "true");
        const names = element("span", "names");
        names.append(element("span", "username", user.username),
            element("span", "name", `${user.firstName} ${user.lastName}`));
        link.append(initials(user), names);

        if (user.notificationCounter > 0 && user.userID !== openID()) {
            const unread = element("span", "unread", user.notificationCounter);
            unread.append(element("span", "hidden-label", " new"));
            link.append(unread);
        } else {
            const day = formatDay(user.lastActivity);
            link.append(element("time", "", day === "Today" ? formatTime(user.lastActivity) : day.replace(/ \d{4}$/, "")));
        }
        item.append(link);
        return item;
    }));
}

//The open chat is in the address, so the back button and a refresh both work
async function showChat() {
    const contact = chatUsers.find(user => user.userID === openID());
    page.classList.toggle("chatting", !!contact);
    document.getElementById("conversation").hidden = !contact;
    document.getElementById("no-chat-open").hidden = !!contact;
    if (contact) {
        document.getElementById("contact-initials").replaceChildren(initials(contact));
        document.getElementById("contact-name").textContent = `${contact.firstName} ${contact.lastName}`;
        document.getElementById("contact-username").textContent = contact.username;
        document.querySelectorAll("[data-contact]").forEach(node => { node.textContent = contact.firstName; });
        await view.open(contact);
        if (matchMedia("(min-width: 761px)").matches) view.input.focus();
    } else {
        view.contact = null;
        client.socket.emit("close-chat");
    }
    await updateChatList();
}

function showNotice() {
    document.getElementById("new-browser").hidden = !client.newBrowser;
    document.getElementById("replaced").hidden = !client.replaced;
}

const addUser = document.getElementById("add-user-dialog");
document.getElementById("add-user").onclick = () => addUser.showModal();
document.getElementById("cancel-add").onclick = () => addUser.close();

const failed = document.getElementById("failed");
const slow = setTimeout(() => {
    failed.textContent = connectionNotice();
    failed.hidden = false;
}, 4000);

//Messages that are still waiting exist only on this page
window.addEventListener("beforeunload", event => { if (view.unsent.size > 0) event.preventDefault(); });

try {
    await client.start();
    showNotice();
    document.getElementById("use-this-browser").onclick = async () => {
        await client.publishKey();
        showNotice();
    };
    client.addEventListener("message", updateChatList);
    client.addEventListener("sent", updateChatList);
    client.addEventListener("connection", ({detail: online}) => { if (online) updateChatList(); });
    //The server sends this page to the login form, unless the login is still good
    client.addEventListener("refused", () => location.reload());
    window.addEventListener("hashchange", showChat);
    await updateChatList();
    clearTimeout(slow);
    failed.hidden = true;
    await showChat();
} catch (error) {
    clearTimeout(slow);
    failed.textContent = error.message;
    failed.hidden = false;
}
