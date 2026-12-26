export function clearComments(list) {
  list.textContent = "";
}

export function addComment(list, comment) {
  const item = document.createElement("li");
  item.innerHTML = "<b>" + comment.author + "</b>: " + comment.text;
  list.appendChild(item);
}
