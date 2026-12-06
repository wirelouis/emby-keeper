window.addEventListener('DOMContentLoaded', function() {
    var statusMsg = document.getElementById("status-msg");
    var statusMsgBadge = document.getElementById("status-msg-badge");
    var tomlBox = document.getElementById('toml-box');
    var editor = CodeMirror(tomlBox, {
        mode: "toml",
        theme: "default",
        lineNumbers: false,
        scrollbarStyle: "overlay",
    });
    editor.setOption('readOnly', true);
    editor.on('change',function(inst){
        statusMsgBadge.classList.add("d-none");
    });

    let configRevision = null;
    const basePrefix = document.documentElement.getAttribute('data-prefix') || '';

    document.getElementById('save-btn').addEventListener('click', function() {
        statusMsg.innerText = '正在保存中';
        statusMsgBadge.classList.remove("d-none");
        axios.post(basePrefix + '/config/save', {"config": editor.getDoc().getValue(), "revision": configRevision})
            .then(async function(response) {
                if (response.data && response.data.saved) {
                    configRevision = response.data.revision;
                    statusMsg.innerText = '已保存，等待运行进程确认';
                    for (let i = 0; i < 12; i++) {
                        await new Promise(resolve => setTimeout(resolve, 1000));
                        try {
                            const state = (await axios.get(basePrefix + '/modules/status')).data;
                            if (state.desired !== configRevision) {
                                statusMsg.innerText = '配置已被其他操作修改';
                                return;
                            }
                            if (state.applied) {
                                statusMsg.innerText = '已保存，运行进程已确认配置';
                                return;
                            }
                            if (state.error && state.requested === configRevision) {
                                statusMsg.innerText = state.error;
                                return;
                            }
                        } catch (_) { break; }
                    }
                    statusMsg.innerText = '已保存，尚未确认生效；请查看服务概览';
                    return;
                }
                const modalBody = document.querySelector('.modal-body');
                if (response.data) {
                    document.getElementById('modal-data').textContent = response.data;
                    modalBody.children[0].style.display = 'none';  // Hide Telegram message
                    modalBody.children[1].style.display = 'block'; // Show hr
                    modalBody.children[2].style.display = 'block'; // Show env var message
                    modalBody.children[3].style.display = 'block'; // Show copy box
                } else {
                    modalBody.children[0].style.display = 'block'; // Show Telegram message
                    modalBody.children[1].style.display = 'none';  // Hide hr
                    modalBody.children[2].style.display = 'none';  // Hide env var message
                    modalBody.children[3].style.display = 'none';  // Hide copy box
                }
                var saveModal = new bootstrap.Modal(document.getElementById('saveModal'));
                saveModal.show();
                statusMsgBadge.classList.add("d-none");
            })
            .catch(function(error) {
                console.error(error);
                statusMsg.innerText = error.response?.data?.error || '保存失败，请检查配置或网络';
            });
    });
    document.getElementById('example-btn').addEventListener('click', function() {
        statusMsg.innerText = '正在加载示例配置';
        statusMsgBadge.classList.remove("d-none");
        axios.get(basePrefix + '/config/example')
            .then(function(response) {
                editor.getDoc().setValue(response.data);
            })
            .catch(function(error) {
                console.error(error);
                statusMsg.innerText = '加载示例配置失败, 请检查您的网络并重试';
            });
    });
    axios.get(basePrefix + '/config/current')
        .then(function (response) {
            configRevision = response.headers["x-config-revision"] || null;
            var statusIcon = document.getElementById("status-icon");
            statusIcon.style.backgroundColor = "green";
            editor.getDoc().setValue(response.data);
        })
        .catch(function (error) {
            if (error.response && error.response.status === 404) {
                statusMsg.innerText = '当前无配置设置, 请点击"示例"按钮以加载示例配置';
                statusMsgBadge.classList.remove("d-none");
            } else if (error.response && error.response.status === 400) {
                statusMsg.innerText = '当前配置字符串无效, 请点击"示例"按钮以加载示例配置';
                statusMsgBadge.classList.remove("d-none");
            } else {
                console.error(error);
                statusMsg.innerText = '无法连接, 请刷新页面';
                statusMsgBadge.classList.remove("d-none");
            }
        })
        .finally(function () {
            editor.setOption('readOnly', false);
        });
    function showCopyTooltip(text, event) {
        const tooltip = document.createElement('div');
        tooltip.className = 'copy-tooltip';
        tooltip.textContent = text;
        tooltip.style.left = `${event.pageX + 10}px`;
        tooltip.style.top = `${event.pageY + 10}px`;
        document.body.appendChild(tooltip);
        setTimeout(() => tooltip.remove(), 1000);
    }

    function copyText(text, event) {
        navigator.clipboard.writeText(text).then(() => {
            showCopyTooltip('已复制', event);
        }).catch(() => {
            showCopyTooltip('复制失败', event);
        });
    }

    document.getElementById('env-name').addEventListener('click', function(e) {
        copyText('EK_CONFIG', e);
    });

    document.getElementById('modal-data-box').addEventListener('click', function(e) {
        const modalData = document.getElementById('modal-data').textContent;
        copyText(modalData, e);
    });
})
