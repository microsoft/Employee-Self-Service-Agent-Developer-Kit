// Copyright (c) Microsoft Corporation.
// Licensed under the MIT License.

using System;
using System.Diagnostics;
using System.IO;
using System.Text;

// .NET Framework deliberately avoids the .NET Core discovery settings it isolates.
internal static class PacLauncher
{
    private static string Quote(string argument)
    {
        var result = new StringBuilder("\"");
        int backslashes = 0;
        foreach (char character in argument)
        {
            if (character == '\\')
            {
                backslashes++;
                continue;
            }
            result.Append('\\', character == '"' ? backslashes * 2 + 1 : backslashes);
            result.Append(character);
            backslashes = 0;
        }
        return result.Append('\\', backslashes * 2).Append('"').ToString();
    }

    private static int Main(string[] arguments)
    {
        try
        {
            string directory = AppDomain.CurrentDomain.BaseDirectory;
            string[] runtime = File.ReadAllLines(Path.Combine(directory, "pac.runtime"));
            if (runtime.Length != 2 ||
                (runtime[1] != "DOTNET_ROOT_X64" && runtime[1] != "DOTNET_ROOT_ARM64"))
            {
                throw new InvalidDataException("Invalid PAC runtime configuration.");
            }
            var commandLine = new StringBuilder();
            foreach (string argument in arguments)
            {
                if (commandLine.Length != 0)
                {
                    commandLine.Append(' ');
                }
                commandLine.Append(Quote(argument));
            }
            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(directory, "tool", "pac.exe"),
                Arguments = commandLine.ToString(),
                UseShellExecute = false
            };
            start.EnvironmentVariables["DOTNET_ROOT"] = runtime[0];
            start.EnvironmentVariables[runtime[1]] = runtime[0];
            using (Process process = Process.Start(start))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine("PAC launcher failed: " + exception.Message);
            return 1;
        }
    }
}
