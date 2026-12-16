//Suggests friends of friends, using the tree and breadth-first search in connections.js
import {api, element} from "./functions.js";
import {tree, bfs} from "./connections.js";

const list = document.getElementById("recommendations-list");

const root = tree.addRoot(Number(list.dataset.userId));
for (const friend of await api(`/get-connections/${root.value}`)) {
    const node = root.addChild(friend);
    for (const friendOfFriend of await api(`/get-connections/${friend.userID}`)) node.addChild(friendOfFriend);
}

const recommendations = bfs(root);
document.getElementById("no-recommendations").hidden = recommendations.length > 0;

for (const {value, parent} of recommendations) {
    const item = element("li");
    const person = element("div");
    person.append(element("p", "name", `${value.firstName} ${value.lastName}`),
        element("p", "small", `${value.username}, known by ${parent}`));
    const button = element("button", "link", "Add");
    button.setAttribute("aria-label", `Add ${value.firstName} ${value.lastName}`);
    button.onclick = async () => {
        button.disabled = true;
        await api(`/insert-connection/${value.userID}`, {method: "POST"});
        location.href = `/dashboard#${value.userID}`;
    };
    item.append(person, button);
    list.append(item);
}
