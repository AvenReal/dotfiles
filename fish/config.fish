# Auto sart hyprland on start
if status is-login
    if test -z "$WAYLAND_DISPLAY" && test "$XDG_VTNR" = "1"
        exec Hyprland
    end
end

# Load wallpaper-coherent color palette (Nord Theme)
if test -f (status dirname)/conf.d/colors.fish
    source (status dirname)/conf.d/colors.fish
end

if status is-interactive
    # Commands to run in interactive sessions can go here
end
alias c="clear"
alias cl="clear && ls"
alias l="ls"

function ls --wraps=eza
    if test (count $argv) -eq 1 -a -f "$argv[1]"
        if type -q bat
            command bat $argv
        else
            command cat $argv
        end
    else if type -q eza
        command eza --icons=auto $argv
    else
        command ls --color $argv
    end
end

function cat --wraps=bat
    if test (count $argv) -eq 1 -a -d "$argv[1]"
        if type -q eza
            command eza --icons=auto $argv
        else
            command ls $argv
        end
    else if type -q bat
        command bat $argv
    else
        command cat $argv
    end
end

function cd
    builtin cd $argv; and ls
end

function fish_greeting
end
