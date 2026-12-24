"""Slash command handlers extracted from bot routing module."""

from __future__ import annotations

import coco.bot as bot
from telegram import Update
from telegram.ext import ContextTypes

from .run_watchdog import clear_run_watch_state

_COMMAND_HANDLER_NAMES = {
    "start_command",
    "folder_command",
    "history_command",
    "unbind_command",
    "esc_command",
    "queue_command",
    "approvals_command",
    "mentions_command",
    "allowed_command",
    "plugins_command",
    "skills_command",
    "apps_command",
    "looper_command",
    "worktree_command",
    "restart_command",
    "resume_command",
    "status_command",
    "goal_command",
    "model_command",
    "fast_command",
    "coco_command",
    "voice_command",
    "transcription_command",
    "update_command",
}


def _sync_bot_globals() -> None:
    """Refresh handler globals from coco.bot for patch-friendly behavior."""
    target_globals = globals()
    for name, value in bot.__dict__.items():
        if name.startswith("__") or name in _COMMAND_HANDLER_NAMES:
            continue
        target_globals[name] = value


def _scoped_chat_id(update: Update) -> int | None:
    """Return group chat_id for topic-scoped bindings, else None."""
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        return chat.id
    return None


async def _ensure_chat_allowed(update: Update) -> bool:
    """Reject commands in groups not present in ALLOWED_GROUP_IDS."""
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        return True
    if config.is_group_allowed(chat.id):
        return True
    message = update.effective_message
    if message:
        await safe_reply(message, "❌ This group is not allowed to use this bot.")
    return False


_GENERAL_CONTROL_LOCKED_TEXT = (
    "🔒 General is CoCo's permanent control channel. This action is disabled "
    "here—use a named topic for folders, /resume, /worktree, or /unbind."
)


def _is_reserved_general(thread_id: int | None, chat_id: int | None) -> bool:
    return bool(thread_id == GENERAL_TOPIC_THREAD_ID and int(chat_id or 0))


def _resolve_looper_session_user(
    *,
    caller_user_id: int,
    thread_id: int,
    chat_id: int | None,
) -> tuple[int | None, str | None]:
    """Resolve and authorize the topic owner used by `/looper` mutations."""
    if not _is_reserved_general(thread_id, chat_id):
        return caller_user_id, None

    control = session_manager.get_coco_control_topic(int(chat_id or 0))
    if control is None:
        return None, _COCO_CONTROL_UNCONFIGURED_TEXT
    if control.thread_id != GENERAL_TOPIC_THREAD_ID:
        return (
            None,
            "⏳ CoCo's General control migration is still pending. Retry after "
            "the remote machine is online.",
        )
    target_user_id = int(control.user_id)
    if not _can_coco_control_target(
        caller_user_id=caller_user_id,
        target_user_id=target_user_id,
        chat_id=chat_id,
    ):
        return None, f"❌ {_COCO_CONTROL_PERMISSION_DENIED_TEXT}"
    return target_user_id, None


def _extract_history_text_from_content(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            text = block.strip()
            if text:
                parts.append(text)
            continue
        if not isinstance(block, dict):
            continue
        text_val = block.get("text")
        if isinstance(text_val, str):
            text = text_val.strip()
            if text:
                parts.append(text)
            continue
        args_val = block.get("arguments")
        if isinstance(args_val, str):
            text = args_val.strip()
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def _render_app_server_history(
    payload: dict[str, object],
    *,
    display_name: str,
    max_items: int = 20,
) -> str:
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raw_items = payload.get("messages")
    if not isinstance(raw_items, list):
        raw_items = []

    rows: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if not isinstance(role, str) or role not in {"user", "assistant"}:
            continue
        text = _extract_history_text_from_content(item.get("content"))
        if not text:
            text = _extract_history_text_from_content(item.get("input"))
        if not text:
            text = _extract_history_text_from_content(item.get("output"))
        if not text:
            continue
        prefix = "👤" if role == "user" else "🤖"
        rows.append(f"{prefix} {text}")

    if not rows:
        return f"📋 [{display_name}] No messages yet."

    recent_rows = rows[-max_items:]
    text = "\n\n".join([f"📋 [{display_name}] Recent messages", *recent_rows])
    if len(text) > 3900:
        text = text[-3900:]
        text = f"📋 [{display_name}] Recent messages\n\n…(truncated)\n{text}"
    return text


def _extract_goal_status_and_text(payload: object) -> tuple[str, str]:
    """Normalize one native goal response into (status, text)."""
    if not isinstance(payload, dict):
        return "", ""

    status = ""
    text = ""

    goal_block = payload.get("goal")
    if isinstance(goal_block, dict):
        for key in ("objective", "text", "goal"):
            value = goal_block.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                break
        raw_status = goal_block.get("status")
        if isinstance(raw_status, str) and raw_status.strip():
            status = raw_status.strip().lower()
    elif isinstance(goal_block, str) and goal_block.strip():
        text = goal_block.strip()

    if not text:
        for key in ("objective", "text"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                break
    if not status:
        raw_status = payload.get("status")
        if isinstance(raw_status, str) and raw_status.strip():
            status = raw_status.strip().lower()

    return status, text


def _render_goal_text(payload: object, *, prefix: str = "") -> str:
    """Render one native goal response for Telegram/CLI output."""
    status, text = _extract_goal_status_and_text(payload)
    lines: list[str] = []
    if prefix:
        lines.append(prefix)
    if status:
        lines.append(f"Goal: `{status}`")
    if text:
        lines.append(text)
    if not lines:
        return "No goal is set for this Codex thread."
    return "\n".join(lines)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        if update.message:
            await safe_reply(update.message, "You are not authorized to use this bot.")
        return
    if not await _ensure_chat_allowed(update):
        return

    clear_browse_state(context.user_data)
    thread_id = _get_thread_id(update)
    chat = update.effective_chat
    chat_id = _scoped_chat_id(update)
    chat_type = chat.type if chat else "unknown"
    logger.info(
        "Start command received (user=%d, thread=%s, chat_type=%s)",
        user.id,
        thread_id,
        chat_type,
    )

    if not update.message:
        return

    if _is_reserved_general(thread_id, chat_id):
        await safe_reply(update.message, _GENERAL_CONTROL_LOCKED_TEXT)
        return

    # Capture group chat_id for supergroup forum topic routing.
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    # Must be in a named topic
    if thread_id is None:
        topic_hint = ""
        emsg = update.effective_message
        if chat and chat.type == "supergroup" and getattr(emsg, "is_topic_message", False):
            topic_hint = (
                "\n\nTelegram did not include topic context for this command."
                "\nReply to any message in this topic and send /start again."
            )
        await safe_reply(
            update.message,
            "🤖 *Codex Monitor*\n\n"
            "This chat is not a named topic.\n"
            "Open or create a topic, then use /start inside that topic."
            f"{topic_hint}",
        )
        return

    # If already bound, confirm and return
    wid = session_manager.get_window_for_thread(user.id, thread_id, chat_id=chat_id)
    if wid:
        binding = session_manager.resolve_topic_binding(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        if binding and (binding.codex_thread_id or binding.cwd):
            display = binding.display_name or session_manager.get_display_name(wid)
            if dynamic_video.enabled() and chat_id is not None:
                owner = capture_topic_ownership(user.id, thread_id, chat_id)
                if owner and await bot._offer_fresh_video(
                    update.message, context, user.id, chat_id, thread_id, owner
                ):
                    return
            await safe_reply(
                update.message,
                f"✅ Topic is already bound to `{display}`\n"
                "Send a message in this topic to chat with Codex.",
            )
            return
        session_manager.unbind_thread(user.id, thread_id, chat_id=chat_id)
        clear_queued_topic_inputs(user.id, thread_id, chat_id)
        await clear_queued_topic_dock(
            context.bot, user.id, thread_id, chat_id
        )

    if not _can_user_create_sessions(user.id):
        await safe_reply(
            update.message,
            "❌ You only have single-session access.\n"
            "Ask an admin to add you to an existing session/topic.",
        )
        return

    logger.info("/start: showing directory browser (user=%d, thread=%d)", user.id, thread_id)
    machine_choices = _sorted_machine_choices()
    if len(machine_choices) > 1:
        msg_text, keyboard = await _open_machine_picker(
            context_user_data=context.user_data,
            thread_id=thread_id,
            chat_id=chat_id,
        )
    else:
        local_machine_id, local_machine_name = _local_machine_identity()
        if context.user_data is not None:
            context.user_data[STATE_KEY] = STATE_BROWSING_DIRECTORY
            context.user_data[BROWSE_MACHINE_KEY] = local_machine_id
            context.user_data[BROWSE_MACHINE_NAME_KEY] = local_machine_name
            context.user_data["_pending_thread_id"] = thread_id
            context.user_data.pop("_pending_thread_text", None)
        msg_text, keyboard, subdirs = await _build_directory_browser_for_context(
            context.user_data,
            chat_id=chat_id,
        )
        if context.user_data is not None:
            context.user_data[BROWSE_PAGE_KEY] = 0
            context.user_data[BROWSE_DIRS_KEY] = subdirs
    await safe_reply(update.message, msg_text, reply_markup=keyboard)


async def folder_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Alias for /start folder-picker flow."""
    await start_command(update, context)


async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show message history for the active session or bound thread."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)
    wid = session_manager.resolve_window_for_thread(
        user.id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    if _codex_app_server_enabled():
        binding = session_manager.resolve_topic_binding(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        codex_thread_id = ""
        if binding:
            codex_thread_id = binding.codex_thread_id.strip()
        if not codex_thread_id:
            codex_thread_id = session_manager.get_window_codex_thread_id(wid)
        if not codex_thread_id:
            await safe_reply(
                update.message,
                "❌ No app-server thread is bound to this topic yet.",
            )
            return

        display = (
            (binding.display_name.strip() if binding else "")
            or session_manager.get_display_name(wid)
        )
        try:
            payload = await codex_app_server_client.thread_read(thread_id=codex_thread_id)
        except Exception as e:
            await safe_reply(update.message, f"❌ Failed to read app-server history: {e}")
            return
        await safe_reply(
            update.message,
            _render_app_server_history(payload, display_name=display),
        )
        return

    await send_history(update.message, wid)


async def unbind_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Unbind this topic from its session without killing the window."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = _scoped_chat_id(update)
    if _is_reserved_general(thread_id, chat_id):
        await safe_reply(update.message, _GENERAL_CONTROL_LOCKED_TEXT)
        return
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)
    if thread_id is None:
        await safe_reply(update.message, "❌ This command only works in a topic.")
        return

    wid = session_manager.get_window_for_thread(user.id, thread_id, chat_id=chat_id)
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    display = session_manager.get_display_name(wid)
    session_manager.unbind_thread(user.id, thread_id, chat_id=chat_id)
    await clear_topic_state(
        user.id,
        thread_id,
        context.bot,
        context.user_data,
        chat_id=chat_id,
    )

    await safe_reply(
        update.message,
        f"✅ Topic unbound from session '{display}'.\n"
        "The app-server thread is still active.\n"
        "Send a message to bind to a new session.",
    )


def _extract_active_turn_id(payload: object) -> str:
    """Return the newest in-progress turn id from a thread/read payload."""
    if not isinstance(payload, dict):
        return ""
    thread = payload.get("thread")
    thread_payload = thread if isinstance(thread, dict) else payload
    turns = thread_payload.get("turns")
    if not isinstance(turns, list):
        return ""
    for turn in reversed(turns):
        if not isinstance(turn, dict):
            continue
        status = turn.get("status")
        turn_id = turn.get("id")
        if (
            isinstance(status, str)
            and status.strip().lower() in {"inprogress", "in_progress", "running"}
            and isinstance(turn_id, str)
            and turn_id.strip()
        ):
            return turn_id.strip()
    return ""


async def esc_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Send Escape key to interrupt the assistant."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = _scoped_chat_id(update)
    session_user_id = user.id
    if thread_id == GENERAL_TOPIC_THREAD_ID and int(chat_id or 0):
        control = session_manager.get_coco_control_topic(int(chat_id or 0))
        if control is not None and control.thread_id == GENERAL_TOPIC_THREAD_ID:
            session_user_id = control.user_id
            if not _can_coco_control_target(
                caller_user_id=user.id,
                target_user_id=session_user_id,
                chat_id=chat_id,
            ):
                await safe_reply(
                    update.message,
                    f"❌ {_COCO_CONTROL_PERMISSION_DENIED_TEXT}",
                )
                return
    if chat_id is not None:
        session_manager.set_group_chat_id(session_user_id, thread_id, chat_id)
    wid = session_manager.resolve_window_for_thread(
        session_user_id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    if _codex_app_server_enabled():
        async def _notify_esc_status(text: str) -> None:
            try:
                await safe_reply(update.message, text)
            except Exception as exc:
                logger.warning(
                    "Failed sending /esc status notice (user=%d thread=%s): %s",
                    session_user_id,
                    thread_id,
                    exc,
                )
                emit_telemetry(
                    "esc.telegram_notice_failed",
                    user_id=session_user_id,
                    thread_id=thread_id,
                    error=str(exc),
                )

        async def _cleanup_esc_ui() -> None:
            try:
                await clear_queued_topic_dock(
                    context.bot, session_user_id, thread_id, chat_id
                )
            except Exception as exc:
                logger.warning("Failed clearing /esc queue dock: %s", exc)
            try:
                await enqueue_progress_clear(
                    context.bot,
                    session_user_id,
                    thread_id=thread_id,
                    chat_id=chat_id,
                )
            except Exception as exc:
                logger.warning("Failed clearing /esc progress message: %s", exc)

        codex_thread_id = ""
        binding = session_manager.resolve_topic_binding(
            session_user_id,
            thread_id,
            chat_id=chat_id,
        )
        if binding:
            codex_thread_id = binding.codex_thread_id.strip()
        if not codex_thread_id:
            codex_thread_id = session_manager.get_window_codex_thread_id(wid)

        if codex_thread_id:
            # Fence first: notification handling checks this synchronously, so
            # child/sub-agent output already queued behind the command is muted.
            import coco.bot as bot_mod

            codex_thread_state_key = bot_mod._codex_thread_state_key(
                codex_thread_id,
                session_manager.get_window_machine_id(wid),
            )
            bot_mod._interrupted_codex_threads.add(codex_thread_state_key)
            bot_mod._interrupted_codex_turns[codex_thread_state_key] = ""
            clear_queued_topic_inputs(session_user_id, thread_id, chat_id)
            purged = await cancel_topic_delivery(
                session_user_id, thread_id, chat_id=chat_id
            )
        else:
            purged = 0

        active_turn_id = session_manager.get_window_codex_active_turn_id(wid)
        machine_id = session_manager.get_window_machine_id(wid).strip()
        local_machine_id, _local_machine_name = _local_machine_identity()
        is_remote = bool(machine_id and machine_id != local_machine_id)
        if codex_thread_id and not active_turn_id and not is_remote:
            active_turn_id = codex_app_server_client.get_active_turn_id(codex_thread_id) or ""
        if codex_thread_id and not active_turn_id and not is_remote:
            try:
                thread_payload = await codex_app_server_client.thread_read(
                    thread_id=codex_thread_id,
                    timeout=5.0,
                )
                active_turn_id = _extract_active_turn_id(thread_payload)
            except Exception as e:
                logger.warning(
                    "App-server active-turn recovery failed (thread=%s): %s",
                    codex_thread_id,
                    e,
                )
        if codex_thread_id and active_turn_id:
            bot_mod._interrupted_codex_turns[
                codex_thread_state_key
            ] = active_turn_id
            try:
                if is_remote:
                    await agent_rpc_client.turn_interrupt(
                        machine_id,
                        thread_id=codex_thread_id,
                        turn_id=active_turn_id,
                    )
                else:
                    await codex_app_server_client.turn_interrupt(
                        thread_id=codex_thread_id,
                        turn_id=active_turn_id,
                    )
            except Exception as e:
                # The turn is still live when the interrupt transport fails.
                # Roll back the output fence so its remaining updates are not
                # muted indefinitely while the cached active turn continues.
                bot_mod._interrupted_codex_threads.discard(
                    codex_thread_state_key
                )
                bot_mod._interrupted_codex_turns.pop(
                    codex_thread_state_key,
                    None,
                )
                logger.warning(
                    "App-server interrupt failed (thread=%s turn=%s): %s",
                    codex_thread_id,
                    active_turn_id,
                    e,
                )
                await _cleanup_esc_ui()
                await _notify_esc_status(f"❌ App-server interrupt failed: {e}")
                return
            session_manager.clear_window_codex_turn(wid)
            codex_app_server_client.clear_active_turn(codex_thread_id)
            clear_run_watch_state(
                session_user_id,
                thread_id,
                chat_id=chat_id,
                window_id=wid,
            )
            suffix = f"; discarded {purged} queued update(s)" if purged else ""
            await _cleanup_esc_ui()
            await _notify_esc_status(f"⎋ Interrupted active turn{suffix}")
            return
        if codex_thread_id:
            # No interrupt was sent because no active turn could be confirmed.
            # Do not leave a potentially live turn permanently output-fenced.
            bot_mod._interrupted_codex_threads.discard(
                codex_thread_state_key
            )
            bot_mod._interrupted_codex_turns.pop(
                codex_thread_state_key,
                None,
            )
            session_manager.clear_window_codex_turn(wid)
            codex_app_server_client.clear_active_turn(codex_thread_id)
            clear_run_watch_state(
                session_user_id,
                thread_id,
                chat_id=chat_id,
                window_id=wid,
            )
            await _cleanup_esc_ui()
            await _notify_esc_status(
                "⎋ No foreground turn was visible; queued updates were cleared, but no running turn could be interrupted.",
            )
            return
        await _notify_esc_status("ℹ️ No active turn to interrupt.")
        return

    await safe_reply(update.message, "❌ App-server transport is unavailable.")


async def queue_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Queue a message to run after the current in-progress response completes."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Please use a named topic. Create a new topic to start a session.",
        )
        return

    chat_id = _scoped_chat_id(update)
    session_user_id = (
        _coco_control_owner_user_id(user.id, chat_id)
        if thread_id == GENERAL_TOPIC_THREAD_ID
        else user.id
    )
    if thread_id == GENERAL_TOPIC_THREAD_ID and int(chat_id or 0):
        if not _can_coco_control_target(
            caller_user_id=user.id,
            target_user_id=session_user_id,
            chat_id=chat_id,
        ):
            await safe_reply(
                update.message,
                f"❌ {_COCO_CONTROL_PERMISSION_DENIED_TEXT}",
            )
            return
    if chat_id is not None:
        session_manager.set_group_chat_id(session_user_id, thread_id, chat_id)

    queued_text = _extract_command_args(update.message.text or "")
    if not queued_text:
        await safe_reply(update.message, "Usage: `/q <message>`")
        emit_telemetry(
            "queue.q_command.invalid_usage",
            user_id=session_user_id,
            thread_id=thread_id,
            text_len=0,
        )
        return

    wid = session_manager.resolve_window_for_thread(
        session_user_id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        emit_telemetry(
            "queue.q_command.rejected_unbound",
            user_id=session_user_id,
            thread_id=thread_id,
            text_len=len(queued_text),
        )
        return

    binding = session_manager.resolve_topic_binding(
        session_user_id,
        thread_id,
        chat_id=chat_id,
    )
    if binding is None or (not binding.codex_thread_id and not binding.cwd):
        await safe_reply(
            update.message,
            "❌ Session binding is incomplete. Send a normal message to reinitialize.",
        )
        emit_telemetry(
            "queue.q_command.rejected_incomplete_binding",
            user_id=session_user_id,
            thread_id=thread_id,
            window_id=wid,
            text_len=len(queued_text),
        )
        return
    queue_topic_ownership = capture_topic_ownership(
        session_user_id,
        thread_id,
        chat_id,
    )
    if queue_topic_ownership is None:
        await safe_reply(
            update.message,
            "❌ The topic binding changed before the request could be queued. Retry it.",
        )
        return

    async def _enqueue_for_later(*, native_error: str = "") -> None:
        qsize = enqueue_queued_topic_input(
            session_user_id,
            thread_id,
            queued_text,
            update.message.chat_id,
            update.message.message_id,
            topic_ownership=queue_topic_ownership,
        )
        await _set_hourglass_reaction(update.message)
        await sync_queued_topic_dock(
            context.bot,
            session_user_id,
            thread_id,
            window_id=wid,
            chat_id=update.message.chat_id,
        )
        emit_telemetry(
            "queue.q_internal_enqueued",
            user_id=session_user_id,
            thread_id=thread_id,
            window_id=wid,
            queue_size=qsize,
            used_native_queue=False,
            native_attempts=0,
            native_error=native_error,
            text_len=len(queued_text),
        )
        logger.info(
            "Queued /q input (user=%d, thread=%d, window=%s, size=%d)",
            session_user_id,
            thread_id,
            wid,
            qsize,
        )

    if (
        queued_topic_input_count(session_user_id, thread_id, chat_id) > 0
        or _is_queued_topic_drain_active(session_user_id, thread_id, chat_id)
    ):
        await _enqueue_for_later()
        await _dispatch_next_queued_input(
            context.bot,
            session_user_id,
            thread_id,
            wid,
            chat_id=chat_id,
            preserve_coalesced_wakeup=True,
        )
        return

    if await _is_window_in_progress(
        session_user_id,
        thread_id,
        wid,
        chat_id=chat_id,
    ):
        await _enqueue_for_later()
        return

    success, send_msg = await session_manager.send_topic_text_to_window(
        user_id=session_user_id,
        thread_id=thread_id,
        chat_id=chat_id,
        window_id=wid,
        text=queued_text,
        force_new_turn=True,
        topic_ownership=queue_topic_ownership,
    )
    emit_telemetry(
        "queue.q_immediate_send_result",
        user_id=session_user_id,
        thread_id=thread_id,
        window_id=wid,
        success=success,
        error=send_msg,
        text_len=len(queued_text),
    )
    if not success:
        if session_manager.is_codex_active_writer_error(send_msg):
            await _enqueue_for_later(native_error=send_msg)
            await _dispatch_next_queued_input(
                context.bot,
                session_user_id,
                thread_id,
                wid,
                chat_id=chat_id,
                preserve_coalesced_wakeup=True,
            )
            return
        await safe_reply(update.message, f"❌ {send_msg}")
        return
    note_run_started(
        user_id=session_user_id,
        thread_id=thread_id,
        chat_id=chat_id,
        window_id=wid,
        source="q_immediate",
        pending_text=queued_text,
        expect_response=True,
    )
    await sync_queued_topic_dock(
        context.bot,
        session_user_id,
        thread_id,
        window_id=wid,
        chat_id=update.message.chat_id,
    )
    await _set_eyes_reaction(update.message)


async def approvals_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show/change approval policy for the current bound session."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return
    if not _is_admin_user(user.id):
        await safe_reply(update.message, "❌ Only admins can change session approvals.")
        return
    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Use `/approvals` inside a named topic bound to a session.",
        )
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    wid = session_manager.resolve_window_for_thread(
        user.id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    workspace_dir = _resolve_workspace_dir_for_window(
        user_id=user.id,
        thread_id=thread_id,
        window_id=wid,
    )
    workspace_probe = await _probe_workspace_write_access_for_window(
        wid,
        workspace_dir=workspace_dir,
    )

    await safe_reply(
        update.message,
        _build_approvals_text(
            user.id,
            wid,
            workspace_dir=workspace_dir,
            workspace_probe=workspace_probe,
            defaults_view=False,
        ),
        reply_markup=_build_approvals_keyboard(
            wid,
            defaults_view=False,
            can_use_dangerous=_is_admin_user(user.id),
        ),
    )


async def mentions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show/change mention-only invocation mode for the current bound session."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/mentions` inside a named topic.")
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    wid = session_manager.resolve_window_for_thread(
        user.id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    current_mode = session_manager.get_window_mention_only(wid)
    bot_username = _resolve_bot_username(context)
    mention_example = f"@{bot_username}" if bot_username else "@bot_username"
    raw_args = _extract_command_args(update.message.text or "").strip()
    usage = "Usage: `/mentions` or `/mentions on|off|toggle`"

    if not raw_args:
        state_label = "ON" if current_mode else "OFF"
        if current_mode:
            detail = (
                f"Only messages that mention the bot (for example `{mention_example}`) invoke this session."
            )
        else:
            detail = "Any text message in this topic can invoke this session."
        await safe_reply(
            update.message,
            f"Mention-only mode: `{state_label}`\n{detail}\n\n{usage}",
        )
        return

    action = raw_args.split(maxsplit=1)[0].strip().lower()
    if action in {"on", "mention", "mentions", "mention-only", "mentions-only", "enable"}:
        desired = True
    elif action in {"off", "any", "all", "disable"}:
        desired = False
    elif action in {"toggle", "flip"}:
        desired = not current_mode
    else:
        await safe_reply(update.message, f"❌ Unknown mode `{action}`.\n{usage}")
        return

    session_manager.set_window_mention_only(wid, desired)
    state_label = "ON" if desired else "OFF"
    if desired:
        detail = (
            f"Only messages containing a bot mention (for example `{mention_example}`) "
            "invoke this session. Slash commands still work."
        )
    else:
        detail = "Any text message in this topic can invoke this session."
    await safe_reply(update.message, f"✅ Mention-only mode is now `{state_label}`.\n{detail}")


async def allowed_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage allowlist requests and token approvals."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    usage_text = (
        "Usage:\n"
        "`/allowed`\n"
        "`/allowed request_add <user_id> [display_name]`\n"
        "`/allowed request_remove <user_id>`\n"
        "`/allowed approve <token>`"
    )

    raw_args = _extract_command_args(update.message.text or "")
    if not raw_args:
        _clear_allowed_flow_state(context.user_data)
        await safe_reply(
            update.message,
            _build_allowed_overview_text(user.id),
            reply_markup=_build_allowed_overview_keyboard(user.id),
        )
        return

    parts = raw_args.split(maxsplit=2)
    subcmd = parts[0].strip().lower()

    if subcmd in {"help", "h", "?"}:
        await safe_reply(update.message, usage_text)
        return

    if subcmd in {"approve", "accept"}:
        if not _is_admin_user(user.id):
            await safe_reply(update.message, "❌ Only admins can approve allowlist requests.")
            return
        token = parts[1].strip() if len(parts) >= 2 else ""
        if not token:
            await safe_reply(update.message, "Usage: `/allowed approve <token>`")
            return
        ok, message = _apply_allowed_auth_request_token(
            token,
            acting_user_id=user.id,
        )
        if not ok:
            await safe_reply(update.message, f"❌ {message}")
            return
        await safe_reply(update.message, f"✅ {message}")
        await safe_reply(
            update.message,
            _build_allowed_overview_text(user.id),
            reply_markup=_build_allowed_overview_keyboard(user.id),
        )
        return

    if subcmd in {"request_add", "request-add", "add", "reqadd"}:
        if not _is_admin_user(user.id):
            await safe_reply(update.message, "❌ Only admins can request allowlist changes.")
            return
        if len(parts) < 2:
            await safe_reply(update.message, "Usage: `/allowed request_add <user_id> [display_name]`")
            return
        try:
            target_user_id = int(parts[1].strip())
        except ValueError:
            await safe_reply(update.message, "❌ User ID must be numeric.")
            return
        name = parts[2].strip() if len(parts) >= 3 else ""

        scope = SCOPE_CREATE_SESSIONS
        bind_thread_id: int | None = None
        bind_window_id: str | None = None
        bind_chat_id: int | None = None
        if thread_id is not None:
            wid = session_manager.resolve_window_for_thread(
                user.id,
                thread_id,
                chat_id=chat_id,
            )
            if wid:
                scope = SCOPE_SINGLE_SESSION
                bind_thread_id = thread_id
                bind_window_id = wid
                bind_chat_id = chat_id

        ok, err, request = _queue_allowed_add_request(
            requested_by=user.id,
            new_user_id=target_user_id,
            name=name,
            scope=scope,
            bind_thread_id=bind_thread_id,
            bind_window_id=bind_window_id,
            bind_chat_id=bind_chat_id,
        )
        if not ok or request is None:
            await safe_reply(update.message, f"❌ {err or 'Failed to queue add request.'}")
            return

        delivered, total = await _notify_allowed_auth_token(
            bot=context.bot,
            request=request,
        )
        await safe_reply(
            update.message,
            "✅ Pending add request created.\n"
            f"Target user: `{target_user_id}`\n"
            f"Scope: {_format_scope_label(scope)}\n"
            f"Approval token sent to `{delivered}/{total}` super admins.\n"
            "Paste `/allowed approve <token>` in this group/topic to apply.",
        )
        return

    if subcmd in {"request_remove", "request-remove", "remove", "reqrm", "reqremove"}:
        if not _is_admin_user(user.id):
            await safe_reply(update.message, "❌ Only admins can request allowlist changes.")
            return
        if len(parts) < 2:
            await safe_reply(update.message, "Usage: `/allowed request_remove <user_id>`")
            return
        try:
            target_user_id = int(parts[1].strip())
        except ValueError:
            await safe_reply(update.message, "❌ User ID must be numeric.")
            return

        ok, err, request = _queue_allowed_remove_request(
            requested_by=user.id,
            target_user_id=target_user_id,
        )
        if not ok or request is None:
            await safe_reply(update.message, f"❌ {err or 'Failed to queue remove request.'}")
            return

        delivered, total = await _notify_allowed_auth_token(
            bot=context.bot,
            request=request,
        )
        await safe_reply(
            update.message,
            "✅ Pending remove request created.\n"
            f"Target user: `{target_user_id}`\n"
            f"Approval token sent to `{delivered}/{total}` super admins.\n"
            "Paste `/allowed approve <token>` in this group/topic to apply.",
        )
        return

    await safe_reply(update.message, f"❌ Unknown /allowed action: `{subcmd}`\n\n{usage_text}")


async def skills_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage per-topic enabled Codex skills (from ~/.codex/skills by default)."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Use `/skills` inside a named topic.",
        )
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    catalog = session_manager.discover_codex_skill_catalog()
    resolved_enabled = session_manager.resolve_thread_codex_skills(
        user.id,
        thread_id,
        chat_id=chat_id,
        catalog=catalog,
    )
    enabled_names = [skill.name for skill in resolved_enabled]

    raw_args = _extract_command_args(update.message.text or "")
    if not raw_args:
        await safe_reply(
            update.message,
            _build_skills_overview_text(
                title="Codex Skills",
                noun_plural="skills",
                command_name="skills",
                enabled_skill_names=enabled_names,
                catalog=catalog,
                roots=config.codex_skills_paths,
            ),
        )
        return

    parts = raw_args.split()
    subcmd = parts[0].strip().lower()
    subargs = parts[1:]

    if subcmd in {"list", "ls"}:
        await safe_reply(
            update.message,
            _build_skills_overview_text(
                title="Codex Skills",
                noun_plural="skills",
                command_name="skills",
                enabled_skill_names=enabled_names,
                catalog=catalog,
                roots=config.codex_skills_paths,
            ),
        )
        return

    if subcmd in {"clear", "reset"}:
        session_manager.clear_thread_codex_skills(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        await safe_reply(update.message, "✅ Cleared Codex skills for this topic.")
        await safe_reply(
            update.message,
            _build_skills_overview_text(
                title="Codex Skills",
                noun_plural="skills",
                command_name="skills",
                enabled_skill_names=[],
                catalog=catalog,
                roots=config.codex_skills_paths,
            ),
        )
        return

    if subcmd in {"enable", "on", "use", "add"}:
        if not subargs:
            await safe_reply(update.message, "Usage: `/skills enable <name>`")
            return
        identifier = " ".join(subargs).strip()
        canonical = resolve_skill_identifier(identifier, catalog)
        if not canonical:
            await safe_reply(
                update.message,
                f"❌ Unknown skill: `{identifier}`",
            )
            return
        if canonical not in enabled_names:
            session_manager.set_thread_codex_skills(
                user.id,
                thread_id,
                [*enabled_names, canonical],
                chat_id=chat_id,
            )
            enabled_names.append(canonical)
        await safe_reply(
            update.message, f"✅ Enabled Codex skill `{canonical}` for this topic."
        )
        await safe_reply(
            update.message,
            _build_skills_overview_text(
                title="Codex Skills",
                noun_plural="skills",
                command_name="skills",
                enabled_skill_names=enabled_names,
                catalog=catalog,
                roots=config.codex_skills_paths,
            ),
        )
        return

    if subcmd in {"disable", "off", "remove", "rm"}:
        if not subargs:
            await safe_reply(update.message, "Usage: `/skills disable <name>`")
            return
        identifier = " ".join(subargs).strip()
        canonical = resolve_skill_identifier(identifier, catalog)
        if not canonical:
            await safe_reply(
                update.message,
                f"❌ Unknown skill: `{identifier}`",
            )
            return
        if canonical in enabled_names:
            enabled_names = [name for name in enabled_names if name != canonical]
            session_manager.set_thread_codex_skills(
                user.id,
                thread_id,
                enabled_names,
                chat_id=chat_id,
            )
            await safe_reply(
                update.message, f"✅ Disabled Codex skill `{canonical}` for this topic."
            )
        else:
            await safe_reply(update.message, f"ℹ️ Skill `{canonical}` was not enabled.")
        await safe_reply(
            update.message,
            _build_skills_overview_text(
                title="Codex Skills",
                noun_plural="skills",
                command_name="skills",
                enabled_skill_names=enabled_names,
                catalog=catalog,
                roots=config.codex_skills_paths,
            ),
        )
        return

    await safe_reply(
        update.message,
        "Unknown subcommand.\n"
        "Use `/skills`, `/skills enable <name>`, `/skills disable <name>`, or `/skills clear`.",
    )


async def apps_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage per-topic enabled CoCo apps (local SKILL.md folders)."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Use `/apps` inside a named topic.",
        )
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    _clear_apps_flow_state(context.user_data)

    catalog = session_manager.discover_skill_catalog()
    resolved_enabled = session_manager.resolve_thread_skills(
        user.id,
        thread_id,
        chat_id=chat_id,
        catalog=catalog,
    )
    enabled_names = [skill.name for skill in resolved_enabled]

    raw_args = _extract_command_args(update.message.text or "")
    if not raw_args:
        text, keyboard = _build_apps_overview_payload(
            enabled_names=enabled_names,
            catalog=catalog,
        )
        await safe_reply(
            update.message,
            text,
            reply_markup=keyboard,
        )
        return

    parts = raw_args.split()
    subcmd = parts[0].strip().lower()
    subargs = parts[1:]

    if subcmd in {"list", "ls"}:
        text, keyboard = _build_apps_overview_payload(
            enabled_names=enabled_names,
            catalog=catalog,
        )
        await safe_reply(
            update.message,
            text,
            reply_markup=keyboard,
        )
        return

    if subcmd in {"clear", "reset"}:
        session_manager.clear_thread_skills(user.id, thread_id, chat_id=chat_id)
        await safe_reply(update.message, "✅ Cleared apps for this topic.")
        text, keyboard = _build_apps_overview_payload(
            enabled_names=[],
            catalog=catalog,
        )
        await safe_reply(
            update.message,
            text,
            reply_markup=keyboard,
        )
        return

    if subcmd in {"enable", "on", "use", "add"}:
        if not subargs:
            await safe_reply(update.message, "Usage: `/apps enable <name>`")
            return
        identifier = " ".join(subargs).strip()
        canonical = resolve_skill_identifier(identifier, catalog)
        if not canonical:
            await safe_reply(
                update.message,
                f"❌ Unknown app: `{identifier}`",
            )
            return
        if canonical not in enabled_names:
            session_manager.set_thread_skills(
                user.id,
                thread_id,
                [*enabled_names, canonical],
                chat_id=chat_id,
            )
            enabled_names.append(canonical)
        await safe_reply(update.message, f"✅ Enabled app `{canonical}` for this topic.")
        text, keyboard = _build_apps_overview_payload(
            enabled_names=enabled_names,
            catalog=catalog,
        )
        await safe_reply(
            update.message,
            text,
            reply_markup=keyboard,
        )
        return

    if subcmd in {"disable", "off", "remove", "rm"}:
        if not subargs:
            await safe_reply(update.message, "Usage: `/apps disable <name>`")
            return
        identifier = " ".join(subargs).strip()
        canonical = resolve_skill_identifier(identifier, catalog)
        if not canonical:
            await safe_reply(
                update.message,
                f"❌ Unknown app: `{identifier}`",
            )
            return
        if canonical in enabled_names:
            enabled_names = [name for name in enabled_names if name != canonical]
            session_manager.set_thread_skills(
                user.id,
                thread_id,
                enabled_names,
                chat_id=chat_id,
            )
            await safe_reply(update.message, f"✅ Disabled app `{canonical}` for this topic.")
        else:
            await safe_reply(update.message, f"ℹ️ App `{canonical}` was not enabled.")
        text, keyboard = _build_apps_overview_payload(
            enabled_names=enabled_names,
            catalog=catalog,
        )
        await safe_reply(
            update.message,
            text,
            reply_markup=keyboard,
        )
        return

    await safe_reply(
        update.message,
        "Unknown subcommand.\n"
        "Use `/apps`, `/apps enable <name>`, `/apps disable <name>`, or `/apps clear`.",
    )


async def plugins_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage machine-level Codex plugins via ~/.codex config/cache."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return
    if not _is_admin_user(user.id):
        await safe_reply(update.message, "❌ Only admins can manage Codex plugins.")
        return

    raw_args = _extract_command_args(update.message.text or "").strip()
    inventory = _load_codex_plugin_inventory()

    if not raw_args:
        await safe_reply(update.message, _build_codex_plugins_overview_text(inventory))
        return

    parts = raw_args.split()
    subcmd = parts[0].strip().lower()
    subargs = parts[1:]
    usage = (
        "Use `/plugins`, `/plugins list`, `/plugins search <term>`, "
        "`/plugins install <plugin>`, `/plugins install-id <id> <path>`, `/plugins enable <plugin>`, "
        "`/plugins disable <plugin>`, or `/plugins marketplace ...`."
    )

    if subcmd in {"list", "ls", "status"}:
        await safe_reply(update.message, _build_codex_plugins_overview_text(inventory))
        return

    if subcmd in {"marketplaces", "sources"}:
        await safe_reply(
            update.message,
            _build_codex_marketplaces_overview_text(),
        )
        return

    if subcmd in {"search", "find", "available", "explore"}:
        query = " ".join(subargs).strip()
        matches = _search_codex_marketplace_plugins(query)
        if not query:
            query = "all"
        await safe_reply(
            update.message,
            _build_codex_marketplace_search_text(query, matches),
        )
        return

    if subcmd in {"install", "add"}:
        if not subargs:
            await safe_reply(update.message, "Usage: `/plugins install <plugin>`")
            return
        identifier = " ".join(subargs).strip()
        plugin = _find_codex_plugin(inventory, identifier)
        plugin_id = str(plugin["plugin_id"]) if plugin else ""
        if not plugin_id:
            matches = _search_codex_marketplace_plugins(identifier, limit=20)
            exact = None
            lowered = identifier.lower()
            for item in matches:
                values = {
                    str(item.get("plugin_id", "")).lower(),
                    str(item.get("name", "")).lower(),
                    str(item.get("display_name", "")).lower(),
                }
                if lowered in values:
                    exact = item
                    break
            if exact is None and len(matches) == 1:
                exact = matches[0]
            if exact is None:
                await safe_reply(
                    update.message,
                    _build_codex_marketplace_search_text(identifier, matches),
                )
                return
            plugin_id = str(exact.get("plugin_id", "")).strip()
        if not plugin_id:
            await safe_reply(update.message, f"❌ Unknown Codex plugin: `{identifier}`")
            return
        ok, err = _install_codex_marketplace_plugin(plugin_id)
        if not ok:
            await safe_reply(update.message, f"❌ {err}")
            return
        await safe_reply(
            update.message,
            (
                f"✅ Installed Codex plugin `{plugin_id}`.\n"
                "Start a new Codex thread if you want the newly installed plugin surface immediately."
            ),
        )
        await safe_reply(
            update.message,
            _build_codex_plugins_overview_text(_load_codex_plugin_inventory()),
        )
        return

    if subcmd in {"install-id", "install-path", "add-id"}:
        try:
            parsed = shlex.split(raw_args)
        except ValueError as e:
            await safe_reply(update.message, f"❌ Failed to parse arguments: {e}")
            return
        if len(parsed) < 3:
            await safe_reply(
                update.message,
                "Usage: `/plugins install-id <plugin-id> <source-path>`",
            )
            return
        plugin_id = parsed[1].strip()
        source_path = parsed[2].strip()
        ok, err = _install_codex_plugin_from_source(plugin_id, source_path)
        if not ok:
            await safe_reply(update.message, f"❌ {err}")
            return
        await safe_reply(
            update.message,
            (
                f"✅ Installed Codex plugin `{plugin_id}` from `{source_path}`.\n"
                "Start a new Codex thread if you want the newly installed plugin surface immediately."
            ),
        )
        await safe_reply(
            update.message,
            _build_codex_plugins_overview_text(_load_codex_plugin_inventory()),
        )
        return

    if subcmd == "marketplace":
        if not subargs:
            await safe_reply(
                update.message,
                "Use `/plugins marketplace list`, `/plugins marketplace add <source>`, "
                "`/plugins marketplace upgrade [name]`, or `/plugins marketplace remove <name>`.",
            )
            return
        action = subargs[0].strip().lower()
        extra = subargs[1:]
        if action == "list":
            await safe_reply(update.message, _build_codex_marketplaces_overview_text())
            return
        if action not in {"add", "upgrade", "remove"}:
            await safe_reply(
                update.message,
                "Unknown marketplace action.\n"
                "Use `/plugins marketplace list|add|upgrade|remove`.",
            )
            return
        if action == "add" and not extra:
            await safe_reply(update.message, "Usage: `/plugins marketplace add <source>`")
            return
        if action == "remove" and not extra:
            await safe_reply(update.message, "Usage: `/plugins marketplace remove <name>`")
            return
        ok, result = _run_codex_marketplace_command([action, *extra])
        if not ok:
            await safe_reply(update.message, f"❌ {result}")
            return
        await safe_reply(update.message, f"✅ Marketplace command succeeded.\n{result}")
        if action in {"add", "upgrade", "remove"}:
            await safe_reply(update.message, _build_codex_marketplaces_overview_text())
        return

    if subcmd not in {"enable", "on", "disable", "off"}:
        await safe_reply(update.message, f"Unknown subcommand.\n{usage}")
        return

    if not subargs:
        verb = "enable" if subcmd in {"enable", "on"} else "disable"
        await safe_reply(update.message, f"Usage: `/plugins {verb} <plugin>`")
        return

    identifier = " ".join(subargs).strip()
    plugin = _find_codex_plugin(inventory, identifier)
    if not plugin:
        await safe_reply(update.message, f"❌ Unknown Codex plugin: `{identifier}`")
        return

    desired_enabled = subcmd in {"enable", "on"}
    if bool(plugin.get("enabled")) == desired_enabled:
        state = "enabled" if desired_enabled else "disabled"
        await safe_reply(
            update.message,
            f"ℹ️ Codex plugin `{plugin['plugin_id']}` is already {state}.",
        )
        return

    ok, err = _set_codex_plugin_enabled(str(plugin["plugin_id"]), desired_enabled)
    if not ok:
        await safe_reply(update.message, f"❌ {err}")
        return

    state_word = "Enabled" if desired_enabled else "Disabled"
    await safe_reply(
        update.message,
        (
            f"✅ {state_word} Codex plugin `{plugin['plugin_id']}`.\n"
            "Start a new Codex thread if you want the updated plugin surface immediately."
        ),
    )
    await safe_reply(
        update.message,
        _build_codex_plugins_overview_text(_load_codex_plugin_inventory()),
    )


async def looper_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage recurring plan nudges for one topic."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Use `/looper` inside a named topic.",
        )
        return

    chat_id = _scoped_chat_id(update)
    session_user_id, scope_error = _resolve_looper_session_user(
        caller_user_id=user.id,
        thread_id=thread_id,
        chat_id=chat_id,
    )
    if scope_error:
        await safe_reply(update.message, scope_error)
        return
    assert session_user_id is not None
    if chat_id is not None:
        session_manager.set_group_chat_id(session_user_id, thread_id, chat_id)

    wid = session_manager.resolve_window_for_thread(
        session_user_id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    raw_args = _extract_command_args(update.message.text or "")
    if not raw_args:
        state = get_looper_state(
            user_id=session_user_id,
            chat_id=chat_id,
            thread_id=thread_id,
        )
        await safe_reply(
            update.message,
            _build_looper_overview_text(state=state),
        )
        return

    try:
        parts = shlex.split(raw_args)
    except ValueError as e:
        await safe_reply(update.message, f"❌ Invalid command arguments: {e}")
        return
    if not parts:
        state = get_looper_state(
            user_id=session_user_id,
            chat_id=chat_id,
            thread_id=thread_id,
        )
        await safe_reply(update.message, _build_looper_overview_text(state=state))
        return

    subcmd = parts[0].strip().lower()
    subargs = parts[1:]

    if subcmd in {"status", "list", "show"}:
        state = get_looper_state(
            user_id=session_user_id,
            chat_id=chat_id,
            thread_id=thread_id,
        )
        await safe_reply(update.message, _build_looper_overview_text(state=state))
        return

    if subcmd in {"stop", "off", "clear"}:
        stopped = stop_looper(
            user_id=session_user_id,
            chat_id=chat_id,
            thread_id=thread_id,
            reason="manual_stop",
        )
        if not stopped:
            await safe_reply(update.message, "ℹ️ Looper is already off for this topic.")
            return
        await safe_reply(
            update.message,
            (
                "🛑 Looper stopped.\n"
                f"Plan: `{stopped.plan_path}`\n"
                f"Nudges sent: `{stopped.prompt_count}`"
            ),
        )
        return

    if subcmd not in {"start", "on", "run"}:
        await safe_reply(
            update.message,
            "Unknown subcommand.\n"
            "Use `/looper start <plan.md> <keyword>`, `/looper status`, or `/looper stop`.",
        )
        return

    positionals: list[str] = []
    plan_path = ""
    keyword = "done"
    interval_seconds = LOOPER_DEFAULT_INTERVAL_SECONDS
    interval_max_seconds = 0
    limit_seconds = 0
    instructions = ""
    runner_command = ""
    trigger_on_user_message = False
    idx = 0
    while idx < len(subargs):
        token = subargs[idx]
        token_l = token.lower()

        if token_l in {"--runner", "--command"}:
            idx += 1
            if idx >= len(subargs):
                await safe_reply(update.message, "❌ Missing value for `--runner`.")
                return
            runner_command = subargs[idx].strip()
            idx += 1
            continue

        if token_l.startswith("--runner=") or token_l.startswith("--command="):
            _flag, _sep, value = token.partition("=")
            runner_command = value.strip()
            idx += 1
            continue

        if token_l in {"--on-reply", "--trigger-on-reply", "--trigger-on-user-message"}:
            trigger_on_user_message = True
            idx += 1
            continue

        if token_l in {"--every-random", "--interval-random"}:
            if idx + 2 >= len(subargs):
                await safe_reply(update.message, "❌ Missing values for `--every-random`.")
                return
            min_raw = subargs[idx + 1]
            max_raw = subargs[idx + 2]
            min_parsed = _parse_duration_to_seconds(min_raw, default_unit="m")
            max_parsed = _parse_duration_to_seconds(max_raw, default_unit="m")
            if min_parsed is None or max_parsed is None:
                await safe_reply(
                    update.message,
                    f"❌ Invalid randomized interval: `{min_raw}` `{max_raw}`",
                )
                return
            interval_seconds, interval_max_seconds = sorted((min_parsed, max_parsed))
            idx += 3
            continue

        if token_l in {"--every", "--interval"}:
            idx += 1
            if idx >= len(subargs):
                await safe_reply(update.message, "❌ Missing value for `--every`.")
                return
            every_raw = subargs[idx]
            if "-" in every_raw and not every_raw.startswith("-"):
                left_raw, _sep, right_raw = every_raw.partition("-")
                left = _parse_duration_to_seconds(left_raw, default_unit="m")
                right = _parse_duration_to_seconds(right_raw, default_unit="m")
                if left is None or right is None:
                    await safe_reply(update.message, f"❌ Invalid interval: `{subargs[idx]}`")
                    return
                interval_seconds, interval_max_seconds = sorted((left, right))
                idx += 1
                continue
            parsed = _parse_duration_to_seconds(every_raw, default_unit="m")
            if (
                parsed is not None
                and every_raw.isdigit()
                and idx + 1 < len(subargs)
                and _is_duration_unit_token(subargs[idx + 1])
            ):
                combined = f"{every_raw} {subargs[idx + 1]}"
                parsed_combined = _parse_duration_to_seconds(combined, default_unit="m")
                if parsed_combined is not None:
                    parsed = parsed_combined
                    idx += 1
            if parsed is None:
                await safe_reply(update.message, f"❌ Invalid interval: `{subargs[idx]}`")
                return
            interval_seconds = parsed
            interval_max_seconds = 0
            idx += 1
            continue

        if token_l.startswith("--every=") or token_l.startswith("--interval="):
            _flag, _sep, value = token.partition("=")
            if "-" in value and not value.startswith("-"):
                left_raw, _sep, right_raw = value.partition("-")
                left = _parse_duration_to_seconds(left_raw, default_unit="m")
                right = _parse_duration_to_seconds(right_raw, default_unit="m")
                if left is None or right is None:
                    await safe_reply(update.message, f"❌ Invalid interval: `{value}`")
                    return
                interval_seconds, interval_max_seconds = sorted((left, right))
                idx += 1
                continue
            parsed = _parse_duration_to_seconds(value, default_unit="m")
            if parsed is None:
                await safe_reply(update.message, f"❌ Invalid interval: `{value}`")
                return
            interval_seconds = parsed
            interval_max_seconds = 0
            idx += 1
            continue

        if token_l in {"--limit", "--time-limit", "--ttl"}:
            idx += 1
            if idx >= len(subargs):
                await safe_reply(update.message, "❌ Missing value for `--limit`.")
                return
            limit_raw = subargs[idx]
            parsed = _parse_duration_to_seconds(limit_raw, default_unit="h")
            if (
                parsed is not None
                and limit_raw.isdigit()
                and idx + 1 < len(subargs)
                and _is_duration_unit_token(subargs[idx + 1])
            ):
                combined = f"{limit_raw} {subargs[idx + 1]}"
                parsed_combined = _parse_duration_to_seconds(combined, default_unit="h")
                if parsed_combined is not None:
                    parsed = parsed_combined
                    idx += 1
            if parsed is None:
                await safe_reply(update.message, f"❌ Invalid time limit: `{subargs[idx]}`")
                return
            limit_seconds = parsed
            idx += 1
            continue

        if (
            token_l.startswith("--limit=")
            or token_l.startswith("--time-limit=")
            or token_l.startswith("--ttl=")
        ):
            _flag, _sep, value = token.partition("=")
            parsed = _parse_duration_to_seconds(value, default_unit="h")
            if parsed is None:
                await safe_reply(update.message, f"❌ Invalid time limit: `{value}`")
                return
            limit_seconds = parsed
            idx += 1
            continue

        if token_l in {"--instructions", "--instruction", "--custom"}:
            idx += 1
            instructions = " ".join(subargs[idx:]).strip()
            break

        if token_l.startswith("--instructions=") or token_l.startswith("--custom="):
            _flag, _sep, value = token.partition("=")
            instructions = value.strip()
            idx += 1
            if idx < len(subargs):
                trailing = " ".join(subargs[idx:]).strip()
                if trailing:
                    instructions = f"{instructions} {trailing}".strip()
            break

        positionals.append(token)
        idx += 1

    if runner_command:
        if positionals:
            plan_path = positionals[0].strip()
        if len(positionals) >= 2:
            keyword = positionals[1].strip()
        if len(positionals) > 2 and not instructions:
            instructions = " ".join(positionals[2:]).strip()
    else:
        if len(positionals) < 2:
            await safe_reply(
                update.message,
                (
                    "Usage: `/looper start <plan.md> <keyword> "
                    "[--every 10m|25m-75m] [--every-random 25m 75m] "
                    "[--limit 1h] [--instructions \"...\"] [--on-reply]`\n"
                    "Runner mode: `/looper start --runner \"python script.py\" "
                    "[--every 25m-75m] [--on-reply]`"
                ),
            )
            return
        plan_path = positionals[0].strip()
        keyword = positionals[1].strip()
        if len(positionals) > 2 and not instructions:
            instructions = " ".join(positionals[2:]).strip()

    if interval_seconds < LOOPER_MIN_INTERVAL_SECONDS:
        await safe_reply(
            update.message,
            (
                "❌ Interval is too short. "
                f"Minimum is `{_format_duration_brief(LOOPER_MIN_INTERVAL_SECONDS)}`."
            ),
        )
        return
    if interval_seconds > LOOPER_MAX_INTERVAL_SECONDS:
        await safe_reply(
            update.message,
            (
                "❌ Interval is too long. "
                f"Maximum is `{_format_duration_brief(LOOPER_MAX_INTERVAL_SECONDS)}`."
            ),
        )
        return
    if interval_max_seconds and interval_max_seconds > LOOPER_MAX_INTERVAL_SECONDS:
        await safe_reply(
            update.message,
            (
                "❌ Randomized interval is too long. "
                f"Maximum is `{_format_duration_brief(LOOPER_MAX_INTERVAL_SECONDS)}`."
            ),
        )
        return

    try:
        state = start_looper(
            user_id=session_user_id,
            chat_id=chat_id,
            thread_id=thread_id,
            window_id=wid,
            plan_path=plan_path,
            keyword=keyword,
            interval_seconds=interval_seconds,
            interval_max_seconds=interval_max_seconds,
            limit_seconds=limit_seconds,
            instructions=instructions,
            runner_command=runner_command,
            trigger_on_user_message=trigger_on_user_message,
        )
    except ValueError as e:
        await safe_reply(update.message, f"❌ {e}")
        return

    # If the looper app exists locally, auto-enable it for this topic once.
    auto_enabled = False
    app_catalog = session_manager.discover_skill_catalog()
    if "looper" in app_catalog:
        enabled = [
            item.name
            for item in session_manager.resolve_thread_skills(
                session_user_id,
                thread_id,
                chat_id=chat_id,
                catalog=app_catalog,
            )
        ]
        if "looper" not in enabled:
            session_manager.set_thread_skills(
                session_user_id,
                thread_id,
                [*enabled, "looper"],
                chat_id=chat_id,
            )
            auto_enabled = True

    interval_label = _format_duration_brief(state.interval_seconds)
    first_nudge_label = interval_label
    if getattr(state, "interval_max_seconds", 0) and state.interval_max_seconds > state.interval_seconds:
        interval_label = (
            f"{_format_duration_brief(state.interval_seconds)}-"
            f"{_format_duration_brief(state.interval_max_seconds)}"
        )
        first_nudge_label = f"{interval_label} randomized"

    lines = [
        "✅ Looper started for this topic.",
        f"Plan file: `{state.plan_path or '(runner mode)'}`",
        f"Completion keyword: `{state.keyword}`",
        f"Interval: `{interval_label}`",
    ]
    if state.deadline_at > 0:
        lines.append(
            f"Time limit: `{_format_duration_brief(int(state.deadline_at - state.started_at))}`"
        )
    else:
        lines.append("Time limit: `(none)`")
    lines.append(f"First nudge in: `{first_nudge_label}`")
    if getattr(state, "trigger_on_user_message", False):
        lines.append("User reply trigger: `on`")
    if getattr(state, "runner_command", ""):
        lines.append(f"Runner command: `{state.runner_command}`")
    if auto_enabled:
        lines.append("App auto-enabled: `looper`")
    if not getattr(state, "runner_command", ""):
        example_prompt = build_looper_prompt(
            plan_path=state.plan_path,
            keyword=state.keyword,
            instructions=state.instructions,
            deadline_at=state.deadline_at,
        )
        lines.extend(
            [
                "",
                "Example nudge:",
                example_prompt,
            ]
        )
    await safe_reply(update.message, "\n".join(lines))


async def worktree_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Manage git worktrees for the current topic/session."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(
            update.message,
            "❌ Use /worktree inside a named topic bound to a session.",
        )
        return

    chat_id = _scoped_chat_id(update)
    if _is_reserved_general(thread_id, chat_id):
        await safe_reply(update.message, _GENERAL_CONTROL_LOCKED_TEXT)
        return
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    raw_args = _extract_command_args(update.message.text or "")
    if not raw_args:
        _clear_worktree_flow_state(context.user_data)
        await _show_worktree_panel(
            update.message,
            user_id=user.id,
            thread_id=thread_id,
            chat_id=chat_id,
        )
        return

    parts = raw_args.split()
    subcmd = parts[0].lower()
    subargs = parts[1:]

    if subcmd in {"list", "ls"}:
        _clear_worktree_flow_state(context.user_data)
        await _show_worktree_panel(
            update.message,
            user_id=user.id,
            thread_id=thread_id,
            chat_id=chat_id,
        )
        return

    if subcmd in {"new", "create"}:
        if not _can_user_create_sessions(user.id):
            await safe_reply(
                update.message,
                "❌ You do not have permission to create worktrees/sessions.",
            )
            return

        wid = session_manager.resolve_window_for_thread(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        if not wid:
            await safe_reply(update.message, "❌ No session bound to this topic.")
            return

        if not subargs:
            if context.user_data is not None:
                _clear_worktree_flow_state(context.user_data)
                context.user_data[STATE_KEY] = STATE_WORKTREE_NEW_NAME
                context.user_data[WORKTREE_PENDING_THREAD_KEY] = thread_id
                context.user_data[WORKTREE_PENDING_WINDOW_ID_KEY] = wid
            await safe_reply(
                update.message,
                "Send the new worktree name.\nExample: `auth-fix`",
            )
            return

        worktree_name = " ".join(subargs).strip()
        if not worktree_name:
            await safe_reply(update.message, "Usage: `/worktree new <name>`")
            return

        ok, msg = await _create_worktree_from_topic(
            bot=context.bot,
            user_id=user.id,
            thread_id=thread_id,
            worktree_name=worktree_name,
            chat_id=chat_id,
        )
        if ok:
            await safe_reply(update.message, f"✅ {msg}")
        else:
            await safe_reply(update.message, f"❌ {msg}")
        return

    if subcmd == "fold":
        if not _can_user_create_sessions(user.id):
            await safe_reply(
                update.message,
                "❌ You do not have permission to fold worktrees.",
            )
            return
        if not subargs:
            await safe_reply(
                update.message,
                "Usage: `/worktree fold <worktree1> [worktree2 ...]`",
            )
            return
        wid = session_manager.resolve_window_for_thread(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        if not wid:
            await safe_reply(update.message, "❌ No session bound to this topic.")
            return
        workspace_dir, workspace_err = await _resolve_live_workspace_dir_for_window(
            user_id=user.id,
            thread_id=thread_id,
            window_id=wid,
        )
        if not workspace_dir:
            await safe_reply(
                update.message,
                f"❌ {workspace_err or 'No workspace bound to this topic.'}",
            )
            return

        ok, msg = await asyncio.to_thread(
            _fold_worktrees_into_branch,
            target_cwd=Path(workspace_dir),
            selectors=subargs,
        )
        if ok:
            await safe_reply(update.message, f"✅ {msg}")
        else:
            await safe_reply(update.message, f"❌ {msg}")
        return

    await safe_reply(
        update.message,
        "Unknown subcommand.\n"
        "Use `/worktree`, `/worktree new <name>`, or `/worktree fold <wt...>`.",
    )


async def restart_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Restart the CoCo process."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = update.message.chat_id

    if bot._restart_requested:
        await safe_send(
            context.bot,
            chat_id,
            "Restart already in progress.",
            message_thread_id=thread_id,
        )
        return

    _set_restart_notice_target(chat_id, thread_id)
    bot._restart_requested = True
    await safe_send(
        context.bot,
        chat_id,
        _pick_restart_shutdown_message(),
        message_thread_id=thread_id,
    )
    asyncio.create_task(_restart_process_after_delay())


async def _show_resume_panel(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    command_name: str,
) -> None:
    """Render session lifecycle panel in menu-only mode."""
    _sync_bot_globals()
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return
    if not _codex_app_server_preferred():
        await safe_reply(
            update.message,
            f"❌ `/{command_name}` requires Codex app-server transport (`codex_transport=auto|app_server`).",
        )
        return

    thread_id = _get_thread_id(update)
    chat_id = _scoped_chat_id(update)
    if _is_reserved_general(thread_id, chat_id):
        await safe_reply(update.message, _GENERAL_CONTROL_LOCKED_TEXT)
        return
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)
    wid = session_manager.resolve_window_for_thread(
        user.id,
        thread_id,
        chat_id=chat_id,
    )
    if not wid:
        await safe_reply(update.message, "❌ No session bound to this topic.")
        return

    raw_args = _extract_command_args(update.message.text or "").strip()
    ok, text, keyboard = await _build_session_panel_payload(
        user_id=user.id,
        thread_id=thread_id,
        context_user_data=context.user_data,
        chat_id=chat_id,
    )
    if raw_args:
        text = (
            "ℹ️ Text subcommands are disabled. Use the buttons below to choose.\n\n"
            f"{text}"
        )
    await safe_reply(
        update.message,
        text,
        reply_markup=keyboard if ok else None,
    )


async def resume_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menu-only session lifecycle command."""
    await _show_resume_panel(update, context, command_name="resume")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Fetch Codex /status panel and send to Telegram."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return
    if _codex_app_server_preferred() or _codex_app_server_enabled():
        native_sent = await _show_app_server_status(
            update,
            allow_tui_fallback=False,
        )
        if native_sent:
            return
    await safe_reply(update.message, "❌ Failed to fetch status from app-server.")


async def goal_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show/change the native Codex /goal for one topic."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/goal` inside a named topic.")
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)

    raw_args = _extract_command_args(update.message.text or "").strip()
    usage = "Usage: `/goal`, `/goal status`, `/goal set <text>`, or `/goal clear`"
    action, _, remainder = raw_args.partition(" ")
    normalized_action = action.strip().lower()
    remainder = remainder.strip()

    if not raw_args or normalized_action == "status":
        ok, payload, message = await session_manager.get_topic_goal(
            user_id=user.id,
            thread_id=thread_id,
            chat_id=chat_id,
        )
        if not ok:
            prefix = "ℹ️" if "no goal" in message.lower() else "❌"
            await safe_reply(update.message, f"{prefix} {message}")
            return
        await safe_reply(update.message, _render_goal_text(payload))
        return

    if normalized_action == "set":
        if not remainder:
            await safe_reply(update.message, f"❌ Goal text is required.\n{usage}")
            return
        ok, payload, message = await session_manager.set_topic_goal(
            user_id=user.id,
            thread_id=thread_id,
            chat_id=chat_id,
            goal_text=remainder,
        )
        if not ok:
            await safe_reply(update.message, f"❌ {message}")
            return
        await safe_reply(update.message, _render_goal_text(payload, prefix="✅ Goal updated."))
        return

    if normalized_action == "clear":
        ok, _payload, message = await session_manager.clear_topic_goal(
            user_id=user.id,
            thread_id=thread_id,
            chat_id=chat_id,
        )
        if not ok:
            prefix = "ℹ️" if "no goal" in message.lower() else "❌"
            await safe_reply(update.message, f"{prefix} {message}")
            return
        await safe_reply(update.message, "✅ Goal cleared.")
        return

    implicit_goal_text = raw_args.strip()
    ok, payload, message = await session_manager.set_topic_goal(
        user_id=user.id,
        thread_id=thread_id,
        chat_id=chat_id,
        goal_text=implicit_goal_text,
    )
    if not ok:
        await safe_reply(update.message, f"❌ {message}")
        return
    await safe_reply(update.message, _render_goal_text(payload, prefix="✅ Goal updated."))


async def model_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show per-topic Codex model options and reasoning levels."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    chat_id = _group_chat_id(update.effective_chat)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/model` inside a named topic.")
        return
    session_manager.ensure_topic_binding(user.id, thread_id, chat_id=chat_id)
    catalog = _resolve_topic_model_catalog(
        user_id=user.id,
        thread_id=thread_id,
        chat_id=chat_id,
    )
    await safe_reply(
        update.message,
        _build_model_info_text(catalog),
        reply_markup=_build_model_keyboard(catalog),
    )


async def fast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show/change per-topic Codex fast mode using service tier overrides."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/fast` inside a named topic.")
        return

    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)
    session_manager.ensure_topic_binding(user.id, thread_id, chat_id=chat_id)

    selected_tier = session_manager.get_topic_service_tier_selection(
        user.id,
        thread_id,
        chat_id=chat_id,
    )
    current_tier = selected_tier or _load_codex_default_service_tier()
    current_fast_mode = current_tier in {"fast", "ultrafast"}
    raw_args = _extract_command_args(update.message.text or "").strip().lower()
    usage = "Usage: `/fast` or `/fast on|off|toggle` (or `/fast ultrafast`)"

    if not raw_args:
        state_label = (
            "ULTRAFAST"
            if current_tier == "ultrafast"
            else "ON"
            if current_fast_mode
            else "OFF"
        )
        availability_note = (
            "\nUltrafast availability depends on the selected Codex model and account."
            if current_tier == "ultrafast"
            else ""
        )
        await safe_reply(
            update.message,
            (
                f"Fast mode: `{state_label}`\n"
                f"Future turns in this topic {'request' if current_tier == 'ultrafast' else 'use'} "
                f"the `{current_tier}` service tier."
                f"{availability_note}\n\n"
                f"{usage}"
            ),
        )
        return

    action = raw_args.split(maxsplit=1)[0].strip().lower()
    if action in {"on", "fast", "enable"}:
        desired_tier = "fast"
    elif action == "ultrafast":
        desired_tier = "ultrafast"
    elif action in {"off", "disable"}:
        desired_tier = "default"
    elif action in {"toggle", "flip"}:
        desired_tier = "default" if current_fast_mode else "fast"
    else:
        await safe_reply(update.message, f"❌ Unknown mode `{action}`.\n{usage}")
        return

    session_manager.set_topic_service_tier_selection(
        user.id,
        thread_id,
        chat_id=chat_id,
        service_tier=desired_tier,
    )
    state_label = (
        "ULTRAFAST"
        if desired_tier == "ultrafast"
        else "ON"
        if desired_tier == "fast"
        else "OFF"
    )
    availability_note = (
        "\nUltrafast availability depends on the selected Codex model and account."
        if desired_tier == "ultrafast"
        else ""
    )
    await safe_reply(
        update.message,
        (
            f"✅ Fast mode is now `{state_label}`.\n"
            f"Future turns in this topic will {'request' if desired_tier == 'ultrafast' else 'use'} "
            f"the `{desired_tier}` service tier."
            f"{availability_note}"
        ),
    )


async def coco_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show or assign the singleton `/coco` control topic."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/coco` inside a named topic.")
        return
    chat_id = _scoped_chat_id(update)
    if chat_id is not None:
        session_manager.set_group_chat_id(user.id, thread_id, chat_id)
    if thread_id != GENERAL_TOPIC_THREAD_ID:
        await safe_reply(
            update.message,
            "ℹ️ CoCo control is permanently assigned to General. Use `/coco` there.",
        )
        return
    _ensure_default_coco_general_control(
        user_id=user.id,
        thread_id=thread_id,
        chat_id=chat_id,
    )
    control = session_manager.get_coco_control_topic(chat_id)
    control_user_id = control.user_id if control is not None else user.id

    raw_args = _extract_command_args(update.message.text or "").strip()
    if raw_args:
        if not session_manager.is_coco_control_topic(
            user.id,
            thread_id,
            chat_id=chat_id,
        ):
            await safe_reply(
                update.message,
                "❌ This topic is not the active CoCo control topic yet. Run `/coco` and confirm first.",
            )
            return
        parts = raw_args.split(maxsplit=2)
        subcommand = parts[0].strip().lower()
        if subcommand == "topics":
            inventory = _build_coco_topic_inventory_text(
                current_user_id=user.id,
                current_thread_id=thread_id,
                current_chat_id=chat_id,
            )
            await safe_reply(update.message, inventory)
            return
        if subcommand == "doctor":
            await safe_reply(
                update.message,
                await _build_coco_doctor_text(int(chat_id or 0)),
            )
            return
        if subcommand in {"steer", "queue"}:
            if len(parts) < 3:
                await safe_reply(
                    update.message,
                    "Usage: `/coco steer <thread_id|name> <message>` or `/coco queue <thread_id|name> <message>`",
                )
                return
            targets = _resolve_coco_target_topic(
                current_user_id=control_user_id,
                current_thread_id=thread_id,
                current_chat_id=chat_id,
                raw_target=parts[1],
            )
            if not targets:
                await safe_reply(update.message, f"❌ Unknown target topic `{parts[1]}`.")
                return
            if len(targets) > 1:
                await safe_reply(
                    update.message,
                    f"❌ Ambiguous target topic `{parts[1]}`; use the dashboard controls.",
                )
                return
            target = targets[0]
            target_user_id, target_chat_id, target_thread_id, target_binding = target
            if not _can_coco_control_target(
                caller_user_id=user.id,
                target_user_id=target_user_id,
                chat_id=target_chat_id,
            ):
                await safe_reply(
                    update.message,
                    f"❌ {_COCO_CONTROL_PERMISSION_DENIED_TEXT}",
                )
                return
            wid = session_manager.resolve_window_for_thread(
                target_user_id,
                target_thread_id,
                chat_id=target_chat_id,
            )
            if not wid:
                await safe_reply(update.message, "❌ Target topic is not bound to a session yet.")
                return
            payload_text = parts[2].strip()
            if not payload_text:
                await safe_reply(update.message, "❌ Message cannot be empty.")
                return
            target_ownership = capture_topic_ownership(
                target_user_id,
                target_thread_id,
                target_chat_id,
            )
            if target_ownership is None:
                await safe_reply(
                    update.message,
                    "❌ The target topic binding changed before the request "
                    "could be accepted. Retry it.",
                )
                return
            if subcommand == "queue":
                qsize = enqueue_queued_topic_input(
                    target_user_id,
                    target_thread_id,
                    payload_text,
                    update.message.chat_id,
                    update.message.message_id,
                    topic_ownership=target_ownership,
                )
                await sync_queued_topic_dock(
                    context.bot,
                    target_user_id,
                    target_thread_id,
                    window_id=wid,
                    chat_id=update.message.chat_id,
                )
                await safe_reply(
                    update.message,
                    f"✅ Queued topic `{target_thread_id}` (`{str(target_binding.display_name or target_thread_id)}`). Pending: `{qsize}`",
                )
                return
            success, send_msg = await session_manager.send_topic_text_to_window(
                user_id=target_user_id,
                thread_id=target_thread_id,
                chat_id=target_chat_id,
                window_id=wid,
                text=payload_text,
                steer=True,
                topic_ownership=target_ownership,
            )
            if not success:
                await safe_reply(update.message, f"❌ {send_msg}")
                return
            await safe_reply(
                update.message,
                f"✅ Steered topic `{target_thread_id}` (`{str(target_binding.display_name or target_thread_id)}`).",
            )
            return
        await safe_reply(
            update.message,
            "Usage: `/coco`, `/coco doctor`, `/coco topics`, `/coco steer <thread_id|name> <message>`, or `/coco queue <thread_id|name> <message>`",
        )
        return

    dashboard_text, dashboard_keyboard = _build_coco_dashboard(
        chat_id=int(chat_id or 0),
    )
    await safe_reply(
        update.message,
        dashboard_text,
        reply_markup=dashboard_keyboard,
    )


def _build_coco_topic_inventory_text(
    *,
    current_user_id: int,
    current_thread_id: int,
    current_chat_id: int | None,
) -> str:
    lines = ["CoCo control topic inventory", ""]
    control = session_manager.get_coco_control_topic(current_chat_id)
    can_view_all = bool(
        _is_admin_user(current_user_id)
        or (
            control is not None
            and control.thread_id == GENERAL_TOPIC_THREAD_ID
            and control.user_id == current_user_id
        )
    )
    for user_id, chat_id, thread_id, binding in session_manager.iter_topic_bindings():
        if chat_id != current_chat_id:
            continue
        if thread_id == current_thread_id:
            continue
        if not can_view_all and user_id != current_user_id:
            continue
        label = str(binding.display_name or "").strip() or f"thread-{thread_id}"
        workspace = str(binding.cwd or "").strip() or "(no workspace)"
        lines.append(f"- thread `{thread_id}` — `{label}` — `{workspace}`")
    if len(lines) == 2:
        lines.append("(no other topics found in this chat)")
    return "\n".join(lines)


def _resolve_coco_target_topic(
    *,
    current_user_id: int,
    current_thread_id: int,
    current_chat_id: int | None,
    raw_target: str,
) -> list[tuple[int, int | None, int, TopicBinding]]:
    normalized = raw_target.strip()
    if not normalized:
        return []
    by_thread_id: int | None = None
    try:
        by_thread_id = int(normalized)
    except ValueError:
        by_thread_id = None
    lowered = normalized.lower()
    matches: list[tuple[int, int | None, int, TopicBinding]] = []
    for user_id, chat_id, thread_id, binding in session_manager.iter_topic_bindings():
        if chat_id != current_chat_id:
            continue
        if thread_id == current_thread_id:
            continue
        display_name = str(binding.display_name or "").strip().lower()
        if (
            (by_thread_id is not None and thread_id == by_thread_id)
            or (display_name and display_name == lowered)
        ):
            matches.append((user_id, chat_id, thread_id, binding))
    return matches


async def transcription_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show fixed local transcription mode."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    raw_args = _extract_command_args(update.message.text or "").strip().lower()
    runtime = resolve_transcription_runtime("compatible")

    if raw_args:
        await safe_reply(
            update.message,
            "Local transcription is fixed to `COMPATIBLE` on this server. No other modes are available.",
        )
        return

    await safe_reply(
        update.message,
        (
            "Server transcription mode: `COMPATIBLE`\n"
            "Audio transcription always uses the portable local CPU path.\n"
            f"Resolved here: `{runtime.device} / {runtime.compute_type} / {runtime.model_name}`"
        ),
    )


async def voice_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show or change per-topic voice reply mode."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    thread_id = _get_thread_id(update)
    if thread_id is None:
        await safe_reply(update.message, "❌ Use `/voice` inside a named topic.")
        return
    chat_id = _scoped_chat_id(update)
    _ensure_default_coco_general_control(
        user_id=user.id,
        thread_id=thread_id,
        chat_id=chat_id,
    )
    raw_args = _extract_command_args(update.message.text or "").strip().lower()

    if not raw_args or raw_args == "status":
        response_mode = session_manager.get_topic_response_mode(
            user.id,
            thread_id,
            chat_id=chat_id,
        )
        state_label = "ON" if response_mode == "voice" else "OFF"
        await safe_reply(
            update.message,
            (
                f"Voice replies for this topic are currently `{state_label}`.\n"
                f"Default voice: `{get_default_tts_voice()}`\n"
                f"Default speed: `{get_default_tts_speed():.1f}`"
            ),
        )
        return

    if raw_args not in {"on", "off"}:
        await safe_reply(
            update.message,
            "Usage: `/voice`, `/voice status`, `/voice on`, or `/voice off`",
        )
        return

    desired_mode = "voice" if raw_args == "on" else "text"
    session_manager.set_topic_response_mode(
        user.id,
        thread_id,
        chat_id=chat_id,
        response_mode=desired_mode,
    )
    if desired_mode == "voice":
        await safe_reply(
            update.message,
            (
                "✅ Voice replies are now `ON` for this topic.\n"
                f"Current default voice: `{get_default_tts_voice()}`\n"
                f"Current default speed: `{get_default_tts_speed():.1f}`"
            ),
        )
        return

    await safe_reply(update.message, "✅ Voice replies are now `OFF` for this topic.")


async def update_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _sync_bot_globals()
    """Show update panel and optionally run CoCo/Codex upgrade flows."""
    user = update.effective_user
    if not user or not is_user_allowed(user.id):
        return
    if not await _ensure_chat_allowed(update):
        return
    if not update.message:
        return

    raw_args = _extract_command_args(update.message.text or "").strip().lower()
    can_trigger_upgrade = _is_admin_user(user.id)
    if not raw_args or raw_args in {"status", "check", "panel"}:
        text, keyboard = await _build_update_panel_payload(
            can_trigger_upgrade=can_trigger_upgrade,
        )
        await safe_reply(update.message, text, reply_markup=keyboard)
        return

    tokens = raw_args.split()
    if tokens and tokens[0] in {"run", "upgrade"}:
        if not can_trigger_upgrade:
            await safe_reply(update.message, "❌ Only admins can run updates.")
            return
        action = tokens[1] if len(tokens) > 1 else "codex"
        chat_id = update.message.chat_id
        thread_id = _get_thread_id(update)
        if action in {"codex", "cli"}:
            ok, result_text = await _run_codex_upgrade_and_restart(
                chat_id=chat_id,
                thread_id=thread_id,
            )
        elif action in {"coco", "bot", "self"}:
            ok, result_text = await _run_coco_update_and_restart(
                chat_id=chat_id,
                thread_id=thread_id,
            )
        elif action in {"both", "all"}:
            ok, result_text = await _run_both_updates_and_restart(
                chat_id=chat_id,
                thread_id=thread_id,
            )
        else:
            ok = False
            result_text = (
                "Usage: `/update`, `/update status`, `/update run`, "
                "`/update run coco`, or `/update run both`."
            )
        await safe_reply(update.message, result_text)
        return

    await safe_reply(
        update.message,
        "Usage: `/update`, `/update status`, `/update run`, `/update run coco`, or `/update run both`.",
    )
