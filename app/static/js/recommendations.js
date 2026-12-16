//Suggests friends of friends, using the tree and breadth-first search in connections.js
import {api, element, initials} from "./functions.js";
import {tree, bfs} from "./connections.js";

const list = document.getElementById("recommendations-list");
const failed = document.getElementById("suggestions-failed");

function showError(error) {
    failed.textContent = error.message;
    failed.hidden = false;
}

async function findPeople() {
    const root = tree.addRoot(Number(list.dataset.userId));
    for (const friend of await api(`/get-connections/${root.value}`)) {
        const node = root.addChild(friend);
        for (const friendOfFriend of await api(`/get-connections/${friend.userID}`)) node.addChild(friendOfFriend);
    }
    return bfs(root);
}

function showPerson({value: person, parent}) {
    const item = element("li", "person");
    const names = element("p", "names");
    names.append(element("span", "username", person.username),
        element("span", "name", `${person.firstName} ${person.lastName}, knows ${parent}`));
    const button = element("button", "", "Add");
    button.setAttribute("aria-label", `Add ${person.username}`);
    button.onclick = async () => {
        button.disabled = true;
        try {
            await api(`/insert-connection/${person.userID}`, {method: "POST"});
            location.href = `/dashboard#${person.userID}`;
        } catch (error) {
            button.disabled = false;
            showError(error);
        }
    };
    item.append(initials(person), names, button);
    list.append(item);
}

try {
    const people = await findPeople();
    document.getElementById("no-recommendations").hidden = people.length > 0;
    people.forEach(showPerson);
} catch (error) {
    showError(error);
}
